"""Source-scoped identity evidence. Never expose typed decisions to older, global-alias readers."""
from __future__ import annotations

import json
import sqlite3


SCHEMA = '''
CREATE TABLE entity_evidence(
    namespace TEXT NOT NULL, doc TEXT NOT NULL, revision INTEGER NOT NULL,
    page INTEGER NOT NULL, line INTEGER NOT NULL, start INTEGER NOT NULL, message TEXT,
    subject TEXT NOT NULL, target TEXT NOT NULL, anchor TEXT NOT NULL, folded TEXT NOT NULL,
    relation TEXT NOT NULL, rule TEXT NOT NULL, excerpt TEXT NOT NULL, block_hash TEXT NOT NULL,
    entity TEXT, owners TEXT NOT NULL, targets TEXT NOT NULL, issues TEXT NOT NULL,
    PRIMARY KEY(namespace,doc,revision,page,start,rule,subject,target),
    FOREIGN KEY(namespace,doc,revision) REFERENCES documents(namespace,doc,revision)
);
CREATE INDEX evidence_alias ON entity_evidence(namespace,doc,revision,folded,entity);
CREATE INDEX contact_pairs ON entity_evidence(namespace,relation,anchor,folded,doc,revision);
CREATE TABLE alias_profiles(
    proposal INTEGER PRIMARY KEY REFERENCES proposals, relation TEXT NOT NULL,
    binds_name INTEGER NOT NULL, issues TEXT NOT NULL, fingerprint TEXT NOT NULL
);
CREATE INDEX alias_competitors ON proposals(namespace,doc,revision,folded,status);
CREATE INDEX alias_spelling ON proposals(namespace,folded,entity);
'''


def installed(db: sqlite3.Connection) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alias_profiles'").fetchone())


def require_profiles(db: sqlite3.Connection) -> None:
    if not installed(db):
        raise ValueError('For source-scoped aliases, use migrate --output NEW_DB to copy this v2 registry first')


def bind(db: sqlite3.Connection) -> None:
    # Never silently reinterpret old decisions that did not record which relationship was reviewed.
    if not installed(db):
        db.execute('''CREATE TEMP VIEW alias_state AS SELECT p.*, 'unclassified' AS relation,
                   0 AS binds_name, '["needs_rescan"]' AS guards, 0 AS collision,
                   0 AS competing, 0 AS homonym, 0 AS suppressed
                   FROM main.proposals p WHERE p.namespace=scope()''')
    else:
        # Recompute across current revisions at read time; an unrelated namespace or a retired address cannot
        # disqualify a contact. Contact claims never serve as lookup names, even with no conflict.
        db.execute('''CREATE TEMP VIEW contact_conflicts AS WITH pairs AS (
              SELECT DISTINCT anchor,folded FROM main.entity_evidence JOIN current_docs USING(doc,revision)
              WHERE namespace=scope() AND relation='contact')
            SELECT anchor AS spelling,'multiple_mailboxes' AS issue FROM pairs GROUP BY anchor HAVING count(*)>1
            UNION ALL
            SELECT folded,'shared_mailbox' FROM pairs GROUP BY folded HAVING count(*)>1''')
        db.execute('''CREATE TEMP VIEW alias_state AS
          SELECT p.*,coalesce(a.relation,'unclassified') AS relation,coalesce(a.binds_name,0) AS binds_name,
            coalesce(a.issues,'["needs_rescan"]') AS guards,
            EXISTS (SELECT 1 FROM main.proposals r WHERE r.namespace=p.namespace AND r.entity=p.entity
              AND r.folded=p.folded AND r.id!=p.id AND r.status='rejected') AS suppressed,
            EXISTS (SELECT 1 FROM names n WHERE n.kind='entity' AND n.folded=p.folded AND n.id!=p.entity) AS collision,
            EXISTS (SELECT 1 FROM main.proposals q JOIN main.alias_profiles b ON b.proposal=q.id
              WHERE q.namespace=p.namespace AND q.doc=p.doc AND q.revision=p.revision AND q.folded=p.folded
              AND q.entity!=p.entity AND q.status!='rejected' AND b.binds_name) AS competing,
            EXISTS (SELECT 1 FROM main.entity_evidence e JOIN names n ON n.kind='entity' AND n.folded=e.anchor
              WHERE e.namespace=p.namespace AND e.doc=p.doc AND e.revision=p.revision AND e.folded=p.folded
              AND e.entity=p.entity AND n.id!=p.entity) AS homonym
          FROM main.proposals p LEFT JOIN main.alias_profiles a ON a.proposal=p.id WHERE p.namespace=scope()''')
    # Every downstream reader, including the compiler's private snapshot, uses exactly this gate.
    db.execute('''CREATE TEMP VIEW local_names AS
        SELECT id AS proposal, entity AS id, alias AS spelling, folded, relation, doc, revision
        FROM alias_state JOIN current_docs USING(doc,revision)
        WHERE status='accepted' AND binds_name AND guards='[]' AND NOT collision AND NOT competing
              AND NOT homonym AND NOT suppressed''')


def issues(item: dict) -> list[str]:
    issues = json.loads(item.pop('guards') or '[]')
    if item.pop('suppressed'):
        issues.append('rejected_pair')
    for flag, issue in [('collision', 'name_collision'), ('competing', 'competing_entity'),
                        ('homonym', 'ambiguous_subject')]:
        if item.pop(flag) and item['binds_name']:
            issues.append(issue)
    return issues


def describe(db: sqlite3.Connection, row: sqlite3.Row) -> dict:
    item = dict(row)
    reasons = issues(item)
    stale = item['revision'] != item['current_revision']
    if not stale and item['relation'] in ('contact', 'display_name'):
        warnings = db.execute('''SELECT DISTINCT issue FROM contact_conflicts c JOIN main.entity_evidence e
                     ON c.spelling IN (e.anchor,e.folded) WHERE e.namespace=scope() AND e.doc=? AND e.revision=?
                     AND e.entity=? AND e.folded=? AND e.relation=?''',
                              (item['doc'], item['revision'], item['entity'], item['folded'], item['relation']))
        reasons.extend(r[0] for r in warnings)
    item.update(scope='document', binds_name=bool(item['binds_name']), stale=stale,
                can_accept=not stale and not reasons and item['status'] == 'pending', issues=sorted(set(reasons)))
    return item


def ensure_uncontested(db, name, entity, doc):
    """A blocked proposal is not permission to assign a fact to a same-named manifest entity instead."""
    if not db.execute("SELECT 1 FROM names WHERE kind='entity' AND folded=?", (name,)).fetchone():
        return
    params = [name, entity]
    sql = """SELECT 1 FROM alias_state p JOIN current_docs USING(doc,revision)
             WHERE p.folded=? AND p.entity!=? AND p.status!='rejected'
             AND (p.binds_name OR p.relation='unclassified')"""
    if doc is not None:
        sql += ' AND p.doc=?'
        params.append(doc)
    # An unregistered or disputed party may have no proposal at all. It must not silently lose to a global name.
    if installed(db):
        sql += """ UNION ALL SELECT 1 FROM main.entity_evidence e JOIN current_docs USING(doc,revision)
           WHERE e.namespace=scope() AND e.folded=? AND e.entity IS NOT ?
             AND e.relation IN ('has_role','same_as','spelling_variant','supersedes','withdrawn')
             AND NOT EXISTS (SELECT 1 FROM main.proposals n WHERE n.namespace=e.namespace AND n.doc=e.doc
               AND n.revision=e.revision AND n.folded=e.folded AND n.entity=e.entity AND n.status='rejected')"""
        if doc is not None:
            sql += ' AND e.doc=?'
        params *= 2
    if db.execute(sql, params).fetchone():
        raise ValueError(f'Ambiguous entity {name!r}; review the conflicting source or use an explicit @id')


def citation(db, doc, name, owner):
    """Small reproducible pointer for the draft sidecar, not an extra fact or a K premise."""
    if not installed(db):
        return None
    hit = db.execute('''SELECT n.proposal,n.relation,n.spelling,n.doc,n.revision,p.version,d.sha256,
                        e.page,e.line,e.block_hash,e.rule,e.excerpt
                 FROM local_names n JOIN documents d USING(doc,revision)
                 JOIN main.proposals p ON p.id=n.proposal
                 JOIN main.entity_evidence e ON e.namespace=p.namespace AND e.doc=p.doc AND e.revision=p.revision
                   AND e.entity=n.id AND e.folded=n.folded AND e.relation=n.relation
                 JOIN main.mentions m ON m.proposal=p.id AND m.page=e.page AND m.start=e.start
                   AND m.rule=e.rule AND m.block_hash=e.block_hash
                 WHERE n.doc=? AND n.folded=? AND n.id=? ORDER BY e.page,e.start,e.rule LIMIT 1''',
                     (doc, name, owner)).fetchone()
    if hit:
        return dict(hit, entity='@' + owner)
    if not db.execute("SELECT 1 FROM names WHERE kind='entity' AND id=? AND folded=?", (owner, name)).fetchone():
        raise ValueError('Missing source citation for reviewed local name')
    return None
