"""Local alias candidates from explicit definitions, spelling variants and contact lines.

Candidates never bind facts. Only primary names from reviewed manifests seed a scan: an
inferred spelling cannot generate a chain of proposals by way of an earlier decision.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from freehand import artifacts, knowledge_identity as identity
from freehand.entity_resolution import (ADDRESS, BINDING, CANDIDATES, CONTEXT, DENIAL, ROLE, Analysis, Citation,
                                       Observation, valid_alias)
from freehand.knowledge_store import event


def scan(index: sqlite3.Connection, names: dict):
    # Benchmark API: evaluate the whole source before exposing even the first candidate.
    yield from Analysis(index, names).candidates()


def latest(db: sqlite3.Connection, doc: str) -> sqlite3.Row:
    row = db.execute('SELECT * FROM documents JOIN current_docs USING(doc,revision) WHERE doc=?', (doc,)).fetchone()
    if not row:
        raise ValueError('Unknown document in this namespace')
    return row


def verify(digest: str, row: sqlite3.Row) -> None:
    if digest != row['sha256']:
        raise ValueError('Source changed: review the document revision before alias discovery or approval')


def manifest_names(db):
    names = defaultdict(set)
    for owner, name in db.execute("SELECT id,folded FROM names WHERE kind='entity'"):
        names[name].add(owner)
    return names


def source_conflicts(db, index, doc=None) -> set[str]:
    """Check the actual bytes before binding by spelling, even if discover has never been run.

    The scan can only veto a binding. Do not seed extraction with local decisions, write evidence or use a
    rejected rival from a different revision. Explicit @id references do not use spelling resolution.
    """
    names = manifest_names(db)
    if not names:
        return set()
    source = Analysis(index, names)
    rejected = set()
    if doc is not None:
        for owner, alias in db.execute('SELECT id,folded FROM local_names WHERE doc=?', (doc,)):
            names[alias].add(owner)
        rows = db.execute("""SELECT entity,folded FROM proposals JOIN current_docs USING(doc,revision)
                             WHERE namespace=scope() AND doc=? AND status='rejected'""", (doc,))
        rejected = {tuple(row) for row in rows}
    conflicts = source.withdrawn.intersection(names)
    for alias in source.denied.keys() & names.keys():
        if any(names[alias].intersection(names.get(n, ())) for n in source.denied[alias]):
            conflicts.add(alias)
    for alias in source.by_alias.keys() & names.keys():
        for row in source.by_alias[alias]:
            if row.relation not in BINDING or (row.entity, alias) in rejected:
                continue
            if row.entity not in names[alias] or 'disputed' in row.issues:
                conflicts.add(alias)
    return conflicts


def check_reference(name: str, conflicts: set[str]) -> None:
    if not name.strip().startswith('@') and artifacts.normalized(name) in conflicts:
        raise ValueError(f'Ambiguous entity {name!r} in source; check the declaration or use an explicit @id')


def discover(db: sqlite3.Connection, args: argparse.Namespace, key: str | None = None) -> dict:
    identity.require_profiles(db)
    doc = latest(db, args.doc)
    names = manifest_names(db)
    with artifacts.open_index(Path(doc['path'])) as (index, digest, _):
        verify(digest, doc)
        proof = {}
        if path := getattr(args, 'ir', None):
            from freehand import document_ir
            source = document_ir.identity(doc['doc'], args.namespace, digest)
            ir = document_ir.validate(index, source, path)
            proof = dict(ir_sha256=document_ir.fingerprint(ir), extractor=ir['extractor'])
            del ir
        if key is None:
            analysis = Analysis(index, names)
        else:
            analysis = manual(db, index, args, key, names)
    return enqueue(db, doc, analysis, args, key, proof)


def manual(db, index, args, key, names):
    alias = args.alias.strip()
    if (not valid_alias(alias) or not args.alias.isprintable() or not args.quote.strip()
            or not args.quote.isprintable() or not args.reason.strip() or not args.actor.strip()):
        raise ValueError('Provide a plain alias, exact single-line quotation, actor and reason')
    source = index.execute('SELECT text FROM pages WHERE page=?', (args.page,)).fetchone()
    literal = re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', args.quote)
    if not source or args.quote not in source[0] or not literal:
        raise ValueError('Expected the exact alias in a quote on the specified page')
    start = source[0].index(args.quote)
    line = len(source[0][:start+1].splitlines())
    analysis = Analysis(index, names, quote_at=(args.page, line))
    full = source[0][source[0].rfind('\n', 0, start)+1:].split('\n', 1)[0].strip()
    subject, = db.execute("SELECT label FROM terms WHERE kind='entity' AND id=?", (key,)).fetchone()
    folded = artifacts.normalized(alias)
    issues = set(analysis.guards(subject, alias, [key], names))
    matches = [r for r in analysis.by_alias.get(folded, ()) if key in r.owners]
    if any(r.owners and key not in r.owners and r.source.page == args.page and r.source.line == line
           for r in analysis.by_alias.get(folded, ())):
        raise ValueError('Quote identifies another entity')
    if any(r.owners and key not in r.owners and r.relation in BINDING for r in analysis.by_alias.get(folded, ())):
        issues.add('competing_entity')
    issues.update(issue for row in matches for issue in row.issues)
    relations = {r.relation for r in matches}
    if any(r.relation not in CANDIDATES and ((key in r.owners and artifacts.normalized(r.target) == folded)
           or (key in r.targets and artifacts.normalized(r.subject) == folded)) for r in analysis.rows):
        issues.add('non_identity_relation')
    if issues:
        raise ValueError('Cannot propose in this context: ' + ', '.join(sorted(issues)))
    if (not analysis.quote_allowed or CONTEXT.search(ADDRESS.sub('', full)) or DENIAL.search(full)
            or source[0].count(args.quote) != 1):
        raise ValueError('Use an unambiguous quotation outside denied, hypothetical, message or quoted context')
    if len(relations) > 1:
        raise ValueError('Conflicting relationship types')
    relation = next(iter(relations), 'contact' if ADDRESS.fullmatch(alias) else
                    'has_role' if ROLE.fullmatch(alias) else 'same_as')
    cite = Citation(args.page, line, start, args.quote, hashlib.sha256(args.quote.encode()).hexdigest())
    note = Observation(subject, alias, relation, 'manual', cite, (key,), tuple(sorted(names.get(folded, ()))))
    analysis.rows.append(note)
    analysis.by_alias[folded].append(note)
    # Submitting one manual proposal does not consent to saving a whole mailbox or any other proposals.
    analysis.rows = [note]
    return analysis


def encode(items):
    return json.dumps(sorted(items), ensure_ascii=False, separators=(',', ':'))


def record(db, doc, analysis):
    """Save proposed edges, including counter-evidence with no safe entity ID. Never create a term here."""
    added = 0
    for row in analysis.rows:
        c = row.source
        result = db.execute('''INSERT INTO entity_evidence VALUES(scope(),?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT DO UPDATE SET entity=excluded.entity,owners=excluded.owners,targets=excluded.targets,
              issues=excluded.issues WHERE (entity,owners,targets,issues) IS NOT
              (excluded.entity,excluded.owners,excluded.targets,excluded.issues)''',
                            (doc['doc'], doc['revision'], c.page, c.line, c.start, c.message, row.subject, row.target,
                             artifacts.normalized(row.subject), artifacts.normalized(row.target), row.relation,
                             row.rule, c.excerpt, c.block_hash, row.entity, encode(row.owners), encode(row.targets),
                             encode(row.issues)))
        added += result.rowcount
    return added


def profile(db, doc, analysis, inserted):
    changes = 0
    # Preserve previously submitted, cited manual observations across scans of this exact same revision.
    submitted = defaultdict(set)
    for r in db.execute("SELECT entity,folded,relation FROM entity_evidence WHERE namespace=scope() "
                        "AND doc=? AND revision=? AND rule='manual'", (doc['doc'], doc['revision'])):
        submitted[r['entity'], r['folded']].add(r['relation'])
    query = 'SELECT * FROM proposals WHERE namespace=scope() AND doc=? AND revision=?'
    for p in db.execute(query, (doc['doc'], doc['revision'])):
        key, alias = p['entity'], p['folded']
        old = db.execute('SELECT relation,binds_name,issues,fingerprint FROM alias_profiles WHERE proposal=?',
                         (p['id'],)).fetchone()
        if not old and p['status'] != 'pending':
            continue
        rows = analysis.by_alias.get(alias, ())
        related = [r for r in rows if key in r.owners]
        types = {r.relation for r in related} | submitted[key, alias]
        issues = {issue for r in related for issue in r.issues}
        if any(r.entity is None and key not in r.owners for r in rows):
            issues.add('unknown_competitor')
        if any(r.rule == 'field' and r.owners and key not in r.owners for r in rows):
            issues.add('competing_entity')
        if len(types) > 1:
            issues.add('mixed_relations')
        if not types:
            # Do not promote old heuristics the current scan cannot reproduce.
            issues.add('unverified_mention')
        relation = next(iter(types)) if len(types) == 1 else 'unclassified'
        mentions = list(db.execute('SELECT page,start,rule,block_hash FROM mentions WHERE proposal=? '
                                   'ORDER BY page,start,rule', (p['id'],)))
        fingerprint = hashlib.sha256(encode([tuple(m) for m in mentions]).encode()).hexdigest()
        data = (relation, int(relation in BINDING), encode(issues), fingerprint)
        if old and tuple(old) == data:
            continue
        if p['status'] != 'pending':
            issues.add('changed_evidence')
            data = (relation, data[1], encode(issues), fingerprint)
            if old and tuple(old) == data:
                continue
        if p['id'] not in inserted:
            db.execute('UPDATE proposals SET version=version+1 WHERE id=?', (p['id'],))
        db.execute('INSERT OR REPLACE INTO alias_profiles VALUES(?,?,?,?,?)', (p['id'], *data))
        changes += 1
    return changes


def enqueue(db, doc, analysis, args, author_key, proof):
    changed = record(db, doc, analysis)
    inserted = set()
    mentions = 0
    samples = []
    for row in analysis.rows:
        if not row.eligible:
            continue
        key, alias = row.entity, row.target
        folded = artifacts.normalized(alias)
        if blocked(db, key, folded):
            continue
        cur = db.execute('INSERT INTO proposals(namespace,entity,alias,folded,doc,revision) '
                         'VALUES(scope(),?,?,?,?,?) ON CONFLICT DO NOTHING',
                         (key, alias, folded, doc['doc'], doc['revision']))
        if cur.rowcount:
            inserted.add(cur.lastrowid)
            if len(samples) < 20:
                samples.append(dict(entity=key, alias=alias, page=row.source.page,
                                    rule=row.rule, relation=row.relation))
        cur = db.execute('INSERT OR IGNORE INTO mentions SELECT id,?,?,?,?,? FROM proposals '
                         'WHERE namespace=scope() AND entity=? AND folded=? AND doc=? AND revision=?',
                         (*row.mention(), key, folded, doc['doc'], doc['revision']))
        mentions += cur.rowcount
    profiles = profile(db, doc, analysis, inserted)
    details = dict(doc=doc['doc'], revision=doc['revision'], sha256=doc['sha256'], added=len(inserted),
                   mentions=mentions, changed_relationships=changed, changed_profiles=profiles, **proof)
    if inserted or mentions or profiles or changed:
        if author_key is not None:
            event(db, 'propose', dict(details, entity=author_key, alias=args.alias, reason=args.reason), args.actor)
        else:
            event(db, 'discover', details)
    return dict(**details, samples=samples)


def blocked(db: sqlite3.Connection, key: str, folded: str) -> bool:
    return bool(db.execute("SELECT 1 FROM proposals WHERE namespace=scope() AND entity=? AND folded=? "
                           "AND status='rejected'", (key, folded)).fetchone()
                or db.execute("SELECT 1 FROM names WHERE kind='entity' AND id=? AND folded=?",
                              (key, folded)).fetchone())


def mentions(db: sqlite3.Connection, args: argparse.Namespace) -> list[dict]:
    rows = db.execute('SELECT m.*,p.doc,p.revision,d.sha256 FROM mentions m JOIN proposals p ON p.id=m.proposal '
                      'JOIN documents d USING(doc,revision) WHERE p.namespace=scope() AND p.id=? '
                      'ORDER BY page,start,rule LIMIT ? OFFSET ?', (args.id, args.limit + 1, args.offset))
    return [dict(r) for r in rows]


def proposals(db: sqlite3.Connection, args: argparse.Namespace) -> list[dict]:
    sql = '''SELECT p.*,t.label,d.sha256,c.revision AS current_revision
             FROM alias_state p JOIN terms t ON t.kind='entity' AND t.id=p.entity
             JOIN documents d USING(doc,revision) JOIN current_docs c USING(doc)
             WHERE p.namespace=scope()'''
    params = []
    if not args.history:
        sql += " AND p.status='pending' AND p.revision=c.revision"
    if args.doc:
        sql += ' AND p.doc=?'
        params.append(args.doc)
    if not args.history:
        sql += """ AND NOT EXISTS (SELECT 1 FROM proposals n WHERE n.namespace=p.namespace
                    AND n.entity=p.entity AND n.folded=p.folded AND n.status='rejected')
                   AND NOT EXISTS (SELECT 1 FROM names n WHERE n.kind='entity'
                    AND n.id=p.entity AND n.folded=p.folded)"""
    rows = []
    params.extend((args.limit + 1, args.offset))
    for r in db.execute(sql + ' ORDER BY p.id LIMIT ? OFFSET ?', params):
        item = identity.describe(db, r)
        item['mention_count'] = db.execute('SELECT count(*) FROM mentions WHERE proposal=?', (r['id'],)).fetchone()[0]
        item['mentions'] = [dict(m) for m in db.execute('SELECT * FROM mentions WHERE proposal=? '
                                                        'ORDER BY page,start,rule LIMIT 5', (r['id'],))]
        rows.append(item)
    return rows


def review(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    identity.require_profiles(db)
    p = db.execute('SELECT p.*,c.revision AS current_revision FROM alias_state p JOIN current_docs c USING(doc) '
                   'WHERE id=?', (args.id,)).fetchone()
    if not p or p['version'] != args.version:
        raise ValueError('Unknown proposal or stale version; read proposals again')
    p = identity.describe(db, p)
    if (args.action == 'reopen') == (p['status'] == 'pending'):
        raise ValueError('Review pending proposals only; reopen an existing decision first')
    if not args.actor.strip() or not args.reason.strip():
        raise ValueError('Give the reviewer and reason')
    if args.action != 'reopen':
        doc = latest(db, p['doc'])
        if p['revision'] != doc['revision'] or blocked(db, p['entity'], p['folded']):
            raise ValueError('Proposal superseded or already decided')
        if args.action == 'accept':
            with artifacts.open_index(Path(doc['path'])) as (_, digest, _):
                verify(digest, doc)
            if 'name_collision' in p['issues']:
                raise ValueError('Alias belongs to another entity; resolve the collision explicitly')
            if not p['can_accept']:
                raise ValueError('Cannot accept: ' + ', '.join(p['issues']))
    status = {'accept': 'accepted', 'reject': 'rejected', 'reopen': 'pending'}[args.action]
    db.execute('UPDATE proposals SET status=?,version=version+1 WHERE namespace=scope() AND id=?', (status, args.id))
    result = dict(proposal=args.id, version=args.version + 1, entity=p['entity'], alias=p['alias'],
                  relation=p['relation'], scope='document', binds_name=p['binds_name'],
                  doc=p['doc'], revision=p['revision'], previous=p['status'], status=status, reason=args.reason)
    event(db, 'review', result, args.actor)
    return result


def relationships(db, args):
    if not identity.installed(db):
        return []
    sql = '''SELECT e.*,d.sha256,c.revision AS current_revision,p.id AS proposal,p.status AS decision,
                    p.guards,p.binds_name,p.suppressed,p.collision,p.competing,p.homonym
               FROM main.entity_evidence e JOIN documents d USING(doc,revision) JOIN current_docs c USING(doc)
               LEFT JOIN alias_state p ON p.doc=e.doc AND p.revision=e.revision AND p.entity=e.entity
               AND p.folded=e.folded AND p.relation=e.relation
               WHERE e.namespace=scope()'''
    params = []
    if getattr(args, 'revision', None) is not None:
        if not args.doc or args.revision < 1:
            raise ValueError('Use --doc and a positive --revision to select one version')
    elif not args.history:
        sql += ' AND e.revision=c.revision'
    for key in ('doc', 'relation', 'revision', 'message'):
        if value := getattr(args, key, None):
            sql += f' AND e.{key}=?'
            params.append(value)
    if args.entity:
        if not args.entity.startswith('@') or len(args.entity) < 2:
            raise ValueError('Use --entity @id to look for either endpoint')
        sql += ''' AND (EXISTS (SELECT 1 FROM json_each(e.owners) WHERE value=?)
                     OR EXISTS (SELECT 1 FROM json_each(e.targets) WHERE value=?))'''
        params.extend([args.entity[1:]] * 2)
    if args.name:
        sql += ' AND (e.anchor=? OR e.folded=?)'
        params.extend([artifacts.normalized(args.name)] * 2)
    params.extend((args.limit+1, args.offset))
    sql += ' ORDER BY e.doc,e.revision,e.page,e.start,e.rule,e.subject,e.target LIMIT ? OFFSET ?'
    contacts = None
    result = []
    for row in db.execute(sql, params):
        item = dict(row)
        for k in ('owners', 'targets', 'issues'):
            item[k] = json.loads(item[k])
        item.update(stale=item['current_revision'] != item['revision'],
                    scope='message' if item['message'] else 'document',
                    status=item.pop('decision') or 'observed')
        flags = identity.issues(item)
        item['active_name'] = bool(item.pop('binds_name') and not flags and not item['stale']
                                   and item['status'] == 'accepted')
        if not item['stale'] and item['relation'] in ('contact', 'display_name'):
            if contacts is None:
                contacts = dict(db.execute('SELECT spelling,issue FROM contact_conflicts'))
            flags.extend(contacts[s] for s in (item['anchor'], item['folded']) if s in contacts)
        item['issues'] = sorted(set(item['issues'] + flags))
        if item['relation'] in ('represents', 'authorized_by', 'employed_by') and not item['targets']:
            # A mention of a role may point to the holder's clause. It does not identify or authorize the actor.
            refs = db.execute("SELECT DISTINCT entity,page,line FROM entity_evidence WHERE namespace=scope() "
                              "AND doc=? AND revision=? AND folded=? AND relation='has_role' AND issues='[]' "
                              "AND entity IS NOT NULL ORDER BY page,line,entity LIMIT 6",
                              (item['doc'], item['revision'], item['folded']))
            item['role_hints'] = [dict(ref) for ref in refs]
            item['issues'].append('unresolved_target')
        result.append(item)
    return result
