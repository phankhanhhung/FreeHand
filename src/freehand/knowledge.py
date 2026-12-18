"""Explicit, local cross-document bindings. The K engine, not this index, decides facts."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from freehand import artifacts, knowledge_aliases as aliases, knowledge_alignment as alignment, knowledge_store as store
from freehand import knowledge_identity

NAME = r'[^\W\d]\w*'
QUALIFIED = rf'{NAME}(?:\.{NAME})*'


def check_keys(obj: dict, keys: str) -> None:
    if not isinstance(obj, dict):
        raise ValueError('Expected a JSON object.')
    extra = obj.keys() - set(keys.split())
    if extra:
        raise ValueError(f'Unknown field(s): {sorted(extra)}')


def items(obj: dict, key: str) -> list:
    values = obj.get(key, [])
    if not isinstance(values, list):
        raise ValueError(f'{key}: expected an array')
    return values


def text(value: Any, key: str, pattern: str | None = None) -> str:
    if (not isinstance(value, str) or not value.strip() or not value.isprintable()
            or (pattern and not re.fullmatch(pattern, value))):
        raise ValueError(f'Invalid {key}: expected nonempty single-line text' + (' with a valid ID' if pattern else ''))
    return value.strip()


def add_term(db: sqlite3.Connection, kind: str, spec: dict) -> None:
    check_keys(spec, 'id label aliases type' + (' property' if kind == 'concept' else ''))
    key = text(spec.get('id'), 'id', NAME)
    label = text(spec.get('label'), 'label')
    typ = text(spec.get('type'), 'type', QUALIFIED)
    prop = text(spec['property'], 'property', NAME) if 'property' in spec else None
    old = db.execute('SELECT label,k_type,property FROM terms WHERE kind=? AND id=?', (kind, key)).fetchone()
    if old and tuple(old) != (label, typ, prop):
        raise ValueError(f'{kind} @{key}: binding already exists; do not redefine an ID')
    if not old:
        db.execute('INSERT INTO main.terms VALUES (scope(),?,?,?,?,?)', (kind, key, label, typ, prop))
    for alias in [label, *items(spec, 'aliases')]:
        alias = text(alias, 'alias')
        if alias.startswith('@'):
            raise ValueError('Names starting with @ are reserved for IDs')
        folded = artifacts.normalized(alias)
        if kind == 'entity' and db.execute(
                'SELECT 1 FROM proposals WHERE namespace=scope() AND folded=? AND NOT EXISTS '
                "(SELECT 1 FROM names WHERE kind='entity' AND id=? AND folded=?)", (folded, key, folded)).fetchone():
            raise ValueError('Use review for an alias in the proposal history; do not bypass a decision')
        db.execute('INSERT OR IGNORE INTO main.names VALUES (scope(),?,?,?,?)', (kind, key, alias, folded))


def matches(db: sqlite3.Connection, kind: str, name: str | None, *, doc=None, local=False) -> list[dict]:
    sql = 'SELECT * FROM terms WHERE kind=?'
    args = [kind]
    if name:
        if name.startswith('@'):
            sql += ' AND id=?'
            args.append(name[1:])
        else:
            folded = artifacts.normalized(name)
            sql += ' AND id IN (SELECT id FROM names WHERE kind=? AND folded=?'
            args.extend([kind, folded])
            if local and kind == 'entity':
                sql += ' UNION SELECT id FROM local_names WHERE folded=?'
                args.append(folded)
                if doc is not None:
                    sql += ' AND doc=?'
                    args.append(doc)
            sql += ')'
    return [dict(r) for r in db.execute(sql + ' ORDER BY id', args)]


def resolve(db: sqlite3.Connection, kind: str, name: Any, *, doc=None, local=False) -> dict:
    # A new or replacement manifest cannot inherit a reviewed alias, even from the same document ID.
    name = text(name, kind)
    candidates = matches(db, kind, name, doc=doc, local=local)
    if not candidates:
        raise ValueError(f'Unknown {kind}: {name}')
    if len(candidates) != 1:
        choices = ', '.join('@' + r['id'] for r in candidates)
        raise ValueError(f'Ambiguous {kind} {name!r}; specify one of: {choices}')
    if local and kind == 'entity' and not name.startswith('@'):
        knowledge_identity.ensure_uncontested(db, artifacts.normalized(name), candidates[0]['id'], doc)
    return candidates[0]


def catalog(db: sqlite3.Connection, kind: str, name: str | None, doc: str | None = None) -> list[dict]:
    local = kind == 'entity' and db.execute('PRAGMA user_version').fetchone()[0] in (2, store.VERSION)
    rows = matches(db, kind, name, doc=doc, local=local)
    for row in rows:
        row['names'] = [r[0] for r in db.execute('SELECT spelling FROM names WHERE kind=? AND id=? ORDER BY folded',
                                                (kind, row['id']))]
        if local:
            refs = db.execute('SELECT doc,revision,spelling,relation,proposal FROM local_names '
                              'WHERE id=? AND (? IS NULL OR doc=?) ORDER BY doc,folded', (row['id'], doc, doc))
            if local_names := [dict(r) for r in refs]:
                row['local_names'] = local_names
        if kind == 'concept':
            row['relations'] = [dict(r) for r in db.execute(
                'SELECT * FROM relations WHERE source=? OR target=? ORDER BY source,relation,target',
                (row['id'], row['id']))]
    return rows


def page_text(index: sqlite3.Connection, page: int) -> str:
    row = index.execute('SELECT text FROM pages WHERE page=?', (page,)).fetchone()
    if not row:
        raise ValueError(f'No physical page {page}')
    return row[0]


def binding(db: sqlite3.Connection, link: dict, symbols: dict) -> tuple:
    check_keys(link, 'page entity symbol concept value declaration quote signature')
    page = link.get('page')
    if type(page) is not int or not 1 <= page <= artifacts.MAX_PAGES:
        raise ValueError('Expected a positive physical page number')
    concept = resolve(db, 'concept', link.get('concept'))
    symbol = link.get('symbol')
    if 'symbol' in link:
        if text(symbol, 'symbol', NAME) not in symbols or 'entity' in link:
            raise ValueError('Use one declared document symbol or one entity')
        entity = symbols[symbol]
    else:
        entity = resolve(db, 'entity', link['entity']) if 'entity' in link else None
    if entity and entity['k_type'] != concept['k_type']:
        raise ValueError(f"Incompatible types: {entity['k_type']} and {concept['k_type']}")
    declaration = text(link['declaration'], 'declaration') if 'declaration' in link else None
    quote = text(link.get('quote'), 'quote')
    value = None
    if 'value' in link:
        if not entity or not concept['property']:
            raise ValueError('A fact needs an entity and a concept with a K property')
        value = text(link['value'], 'K value')
        # kf form delimiters must not turn an observation into a hole, a comment or another statement.
        if any(s in value for s in ('--', '##', '?')) or '##' in quote or re.search('["“”]', quote):
            raise ValueError('Unsupported kf form delimiter; use a shorter quote or a plain K value')
    elif not declaration and 'signature' not in link:
        raise ValueError('Include a fact value, signature or K declaration reference')
    row = (page, entity and entity['id'], concept['id'], symbol, value, declaration, quote)
    if 'signature' in link:
        if entity:
            raise ValueError('Use a separate concept-level link for a signature, not an entity fact')
        return (*row, alignment.encode(link['signature']))
    return row


def link_digest(links: list[tuple]) -> str:
    return hashlib.sha256(json.dumps(sorted(map(json.dumps, links))).encode()).hexdigest()


def ingest(db: sqlite3.Connection, base: Path, spec: dict) -> dict:
    check_keys(spec, 'id path sha256 symbols links replaces')
    doc = text(spec.get('id'), 'document ID', r'[\w.-]+')
    path = (base / text(spec.get('path'), 'path')).absolute()
    symbols = spec.get('symbols', {})
    if not isinstance(symbols, dict):
        raise ValueError('symbols must map document-local names to entities')
    entities = {text(k, 'symbol', NAME): resolve(db, 'entity', v) for k, v in symbols.items()}
    entries = items(spec, 'links')
    links = list(dict.fromkeys(binding(db, link, entities) for link in entries))
    references = [*symbols.values(), *(link['entity'] for link in entries if 'entity' in link)]
    with artifacts.open_index(path) as (index, digest, _):
        if 'sha256' in spec and spec['sha256'] != digest:
            raise ValueError(f'{doc}: SHA-256 mismatch')
        if any(not ref.strip().startswith('@') for ref in references):
            conflicts = aliases.source_conflicts(db, index)
            for ref in references:
                aliases.check_reference(ref, conflicts)
        last_page = None
        for link in sorted(links, key=lambda row: row[0]):
            page = link[0]
            if last_page != page:
                folded = artifacts.normalized(page_text(index, page))
                last_page = page
            if artifacts.normalized(link[6]) not in folded:
                raise ValueError(f'{doc}: quote not found on physical page {page}')
    # Require the previous revision on replacement so concurrent edits cannot overwrite one another.
    signature = link_digest(links)
    old = db.execute('SELECT * FROM documents WHERE doc=? ORDER BY revision DESC LIMIT 1', (doc,)).fetchone()
    rev = old['revision'] if old else 0
    same = bool(old and (old['sha256'], old['signature'], old['path']) == (digest, signature, str(path)))
    if not same:
        if type(spec.get('replaces', 0)) is not int or spec.get('replaces', 0) != rev:
            raise ValueError(f'{doc}: replacement requires replaces={rev} and the entire updated link set')
        rev += 1
        db.execute('INSERT INTO main.documents VALUES (scope(),?,?,?,?,?)', (doc, rev, str(path), digest, signature))
        db.executemany('INSERT INTO main.links VALUES (scope(),?,?,?,?,?,?,?,?,?)',
                       [(doc, rev, *link[:7]) for link in links])
        alignment.save_signatures(db, doc, rev, [(r[2], r[0], r[6], r[7]) for r in links if len(r) == 8])
        attached = [(r[5], doc, rev, r[2], r[0], r[6]) for r in links if len(r) == 8 and r[5]]
        if attached:
            # Keep the exact owner of a definition when other laws cite the same page and wording.
            db.execute('CREATE TABLE IF NOT EXISTS signature_declarations('
                       'signature INTEGER PRIMARY KEY REFERENCES concept_signatures, declaration TEXT NOT NULL)')
            db.executemany('INSERT INTO signature_declarations SELECT id,? FROM concept_signatures '
                           'WHERE namespace=scope() AND doc=? AND revision=? AND concept=? AND page=? AND quote=?',
                           attached)
    return dict(doc=doc, revision=rev, sha256=digest, links=len(links), unchanged=same)


def read_manifest(manifest: Path) -> dict:
    def unique_fields(pairs: list[tuple]) -> dict:
        result = {}
        for key, val in pairs:
            if key in result:
                raise ValueError(f'Duplicate JSON field: {key}')
            result[key] = val
        return result

    data = json.loads(manifest.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError('Expected a JSON object.')
    return data


def apply(db: sqlite3.Connection, manifest: Path) -> dict:
    data = read_manifest(manifest)
    check_keys(data, 'module entities concepts relations documents')
    module = text(data.get('module'), 'module', QUALIFIED)
    mark = db.total_changes
    if not db.execute('SELECT module FROM registry').fetchone():
        db.execute('INSERT INTO main.namespaces VALUES(scope(),?)', (module,))
    elif registry_module(db) != module:
        raise ValueError('Use a separate registry namespace for a different K module')
    for kind, group in [('entity', 'entities'), ('concept', 'concepts')]:
        for spec in items(data, group):
            add_term(db, kind, spec)
    for edge in items(data, 'relations'):
        check_keys(edge, 'source relation target')
        a = resolve(db, 'concept', edge.get('source'))['id']
        b = resolve(db, 'concept', edge.get('target'))['id']
        if a == b or edge.get('relation') not in ('broader', 'narrower', 'related', 'distinct'):
            raise ValueError('Expected two different concepts and broader, narrower, related or distinct')
        db.execute('INSERT OR IGNORE INTO main.relations VALUES (scope(),?,?,?)', (a, edge['relation'], b))
    docs = [ingest(db, manifest.parent, d) for d in items(data, 'documents')]
    if len({d['doc'] for d in docs}) != len(docs):
        raise ValueError('Only one revision of a document per manifest')
    if db.total_changes != mark:
        details = {k: data[k] for k in ('module', 'entities', 'concepts', 'relations') if k in data}
        details.update(manifest_sha256=hashlib.sha256(json.dumps(data).encode()).hexdigest(), documents=docs)
        store.event(db, 'apply', details)
    return dict(module=module, documents=docs, terms=db.execute('SELECT count(*) FROM terms').fetchone()[0])


def find(db: sqlite3.Connection, args: argparse.Namespace, *, facts: bool = False) -> list[dict]:
    sql = '''SELECT l.doc,l.revision,l.page,l.entity,l.concept,l.symbol,l.value,l.declaration,l.quote,
                    d.sha256,d.path,c.k_type,c.property FROM links l JOIN documents d USING(doc,revision)
             JOIN terms c ON c.kind='concept' AND c.id=l.concept'''
    if not getattr(args, 'history', False):
        sql += ' JOIN current_docs USING(doc,revision)'
    filters, values = [], []
    for field in ('entity', 'concept', 'doc', 'declaration', 'page', 'sha256'):
        value = getattr(args, field, None)
        if value is not None:
            if field == 'entity' and not value.strip().startswith('@'):
                folded = artifacts.normalized(value)
                local = db.execute('PRAGMA user_version').fetchone()[0] in (2, store.VERSION)
                value = resolve(db, field, value, doc=args.doc, local=local)['id']
                primary = "SELECT 1 FROM names WHERE kind='entity' AND folded=?"
                if local and not db.execute(primary, (folded,)).fetchone():
                    if getattr(args, 'history', False):
                        raise ValueError('Use @id for historical links; local names are revision-specific')
                    filters.append('EXISTS (SELECT 1 FROM local_names n WHERE n.folded=? AND n.id=l.entity '
                                   'AND n.doc=l.doc AND n.revision=l.revision)')
                    values.append(folded)
            elif field in ('entity', 'concept'):
                value = resolve(db, field, value)['id']
            filters.append(('d.' if field == 'sha256' else 'l.') + field + '=?')
            values.append(value)
    if facts:
        filters.append('l.value IS NOT NULL')
    if filters:
        sql += ' WHERE ' + ' AND '.join(filters)
    sql += ' ORDER BY l.doc,l.revision,l.page,l.rowid'
    if not facts:
        sql += ' LIMIT ? OFFSET ?'
        values.extend([args.limit + 1, args.offset])
    return [dict(r) for r in db.execute(sql, values)]


def form(db: sqlite3.Connection, module: str, args: argparse.Namespace) -> str:
    # Preserve *all* sources, including contradictory ones, for kf fill / judgments.
    rows = find(db, args, facts=True)
    if not rows:
        raise ValueError('No matching facts in current document revisions')
    return render_form(rows, module, args.scenario, args.ask)


def render_form(rows: list[dict], module: str, scenario: str, asks: list[str]) -> str:
    lines = [f'module: {module}', 'kich-ban: ' + text(scenario, 'scenario', NAME)]
    entities = {r['entity']: r['k_type'] for r in rows}
    for key, typ in sorted(entities.items()):
        lines.append(f'let {key}: {typ}')
    for r in rows:
        lines.append(f"{r['entity']}.{r['property']} = {r['value']} -- {r['doc']}@{r['revision']} "
                     f"p.{r['page']} sha256:{r['sha256']} \"{r['quote']}\"")
    for question in asks:
        if text(question, 'question', rf'{NAME}\.{NAME}').split('.')[0] not in entities:
            raise ValueError(f'Unknown entity in question: {question}')
        lines.append(f'hoi: {question}')
    return '\n'.join(lines)


def paged(rows: list[dict], args: argparse.Namespace) -> dict:
    result = {'results': rows[:args.limit]}
    if len(rows) > args.limit:
        result['next_offset'] = args.offset + args.limit
    return result


def registry_module(db: sqlite3.Connection) -> str:
    row = db.execute('SELECT module FROM registry').fetchone()
    if not row:
        raise ValueError('Unknown namespace; check the namespaces command')
    return row[0]


def inspect_document(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    # A hash also finds renamed copies. A path or supplied ID can point to newer, different bytes.
    with artifacts.open_index(args.file) as (index, digest, _):
        pages = index.execute('SELECT count(*) FROM pages').fetchone()[0]
    sql = """
        SELECT d.doc,d.revision,d.path,d.sha256,c.revision AS current_revision,
               (SELECT count(*) FROM links l WHERE l.doc=d.doc AND l.revision=d.revision) AS links
        FROM documents d JOIN current_docs c ON c.doc=d.doc
        WHERE d.sha256=:digest OR (d.revision=c.revision AND (d.path=:path OR d.doc=:doc))
        ORDER BY d.revision=c.revision DESC,d.sha256=:digest DESC,d.doc,d.revision DESC
        LIMIT :limit OFFSET :offset
    """
    path = str(args.file.absolute())
    params = dict(path=path, digest=digest, doc=args.doc, limit=args.limit + 1, offset=args.offset)
    rows = [dict(row, current=row['revision'] == row['current_revision'], same_path=row['path'] == path,
                 same_content=row['sha256'] == digest) for row in db.execute(sql, params)]
    return dict(sha256=digest, pages=pages, **paged(rows, args))


def suggest(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    # A name in the text is only a candidate. Show homonyms separately, never insert links here.
    names = db.execute('SELECT kind,id,spelling,folded FROM names ORDER BY kind,id,folded').fetchall()
    rows = []
    skipped = 0
    with artifacts.open_index(args.file) as (index, digest, _):
        if args.doc:
            aliases.verify(digest, aliases.latest(db, args.doc))
            names.extend(db.execute("SELECT 'entity',id,spelling,folded FROM local_names "
                                    "WHERE doc=? ORDER BY id,folded", (args.doc,)))
        for page, folded in index.execute('SELECT page,folded FROM pages ORDER BY page'):
            for kind, key, spelling, alias in names:
                if alias not in folded:
                    continue
                m = re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', folded)
                if not m:
                    continue
                if skipped < args.offset:
                    skipped += 1
                    continue
                rows.append(dict(page=page, kind=kind, id=key, name=spelling,
                                 preview=folded[max(0, m.start() - 60):m.end() + 60]))
                if len(rows) > args.limit:
                    return dict(sha256=digest, **paged(rows, args))
    return dict(sha256=digest, **paged(rows, args))


def source(db: sqlite3.Connection, args: argparse.Namespace) -> str:
    row = db.execute('SELECT path,sha256 FROM documents WHERE doc=? AND (? IS NULL OR revision=?) '
                     'ORDER BY revision DESC LIMIT 1', (args.doc, args.revision, args.revision)).fetchone()
    if not row:
        raise ValueError('Unknown document or revision')
    with artifacts.open_index(Path(row['path'])) as (index, digest, _):
        if digest != row['sha256']:
            raise ValueError('Source changed: SHA-256 mismatch; review and apply a new revision')
        return page_text(index, args.page)


def execute(db: sqlite3.Connection, args: argparse.Namespace) -> dict | str:
    if args.operation == 'apply':
        result = apply(db, args.manifest)
        if args.dry_run:
            db.rollback()
            result['dry_run'] = True
        return result
    if args.operation == 'namespaces':
        return dict(results=[dict(r) for r in db.execute('SELECT * FROM namespaces ORDER BY namespace')])
    module = registry_module(db)
    if args.operation == 'signatures':
        rows = alignment.signatures(db, args.history)
        if args.concept:
            key = resolve(db, 'concept', args.concept)['id']
            rows = [r for r in rows if r['concept'] == key]
        if args.doc:
            rows = [r for r in rows if r['doc'] == args.doc]
        return dict(module=module, **paged(rows[args.offset:], args))
    if args.operation == 'alignments':
        concept = resolve(db, 'concept', args.concept)['id'] if args.concept else None
        rows = alignment.queue(db, args.history, status=args.status, concept=concept,
                               offset=0 if args.html else args.offset, limit=None if args.html else args.limit + 1)
        if args.html:
            return alignment.report(rows, args.namespace)
        return dict(module=module, **paged(rows, args))
    if args.operation == 'align':
        rows = alignment.align(db, args.left, args.right, args.queue)
        return dict(module=module, queued=args.queue, total=len(rows), **paged(rows[args.offset:], args))
    if args.operation == 'review-alignment':
        return dict(module=module, **alignment.review(db, args))
    if args.operation == 'rate-proof':
        return alignment.proof(db, args.id)
    if args.operation in ('discover', 'propose'):
        if args.operation == 'propose':
            result = aliases.discover(db, args, resolve(db, 'entity', args.entity)['id'])
        else:
            result = aliases.discover(db, args)
        if args.dry_run:
            db.rollback()
        return dict(module=module, dry_run=args.dry_run, **result)
    if args.operation == 'mentions':
        return dict(module=module, **paged(aliases.mentions(db, args), args))
    if args.operation == 'relationships':
        return dict(module=module, **paged(aliases.relationships(db, args), args))
    if args.operation == 'proposals':
        return dict(module=module, **paged(aliases.proposals(db, args), args))
    if args.operation == 'review':
        return dict(module=module, **aliases.review(db, args))
    if args.operation == 'history':
        rows = db.execute('SELECT * FROM events WHERE namespace=scope() ORDER BY id DESC LIMIT ? OFFSET ?',
                          (args.limit + 1, args.offset))
        return paged([dict(r, details=json.loads(r['details'])) for r in rows], args)
    if args.operation == 'source':
        return source(db, args)
    if args.operation == 'inspect':
        return dict(module=module, **inspect_document(db, args))
    if args.operation == 'suggest':
        return dict(module=module, **suggest(db, args))
    if args.operation == 'form':
        return form(db, module, args)
    if args.operation in ('entity', 'concept'):
        return dict(module=module, results=catalog(db, args.operation, args.name, getattr(args, 'doc', None)))
    if args.operation == 'documents':
        sql = 'SELECT doc,revision,path,sha256 FROM documents'
        if not args.history:
            sql += ' JOIN current_docs USING(doc,revision)'
        rows = db.execute(sql + ' ORDER BY doc,revision LIMIT ? OFFSET ?', (args.limit + 1, args.offset))
        return dict(module=module, **paged([dict(r) for r in rows], args))
    return dict(module=module, **paged(find(db, args), args))


def run(args: argparse.Namespace) -> int:
    try:
        namespace = text(args.namespace, 'namespace', r'[\w.-]+')
        writing = args.operation in ('apply', 'discover', 'review', 'propose', 'review-alignment')
        writing = writing or (args.operation == 'align' and args.queue)
        if not 1 <= getattr(args, 'limit', 20) <= 100 or getattr(args, 'offset', 0) < 0:
            raise ValueError('Use a limit from 1 to 100 and a nonnegative offset')
        uri = args.db.absolute().as_uri() + ('?mode=rw' if writing else '?mode=ro')
        if args.operation == 'compile' and args.module and not args.db.exists():
            uri = ':memory:'
        if args.operation == 'apply' and not args.db.exists():
            if args.dry_run:
                uri = ':memory:'
            else:
                args.db.touch(mode=0o600, exist_ok=True)
        with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
            version = store.schema_version(db)
            if args.operation == 'compile':
                from freehand import knowledge_compile
                if version == 1:
                    raise ValueError('Compile with a v2 or v3 registry: migrate --output NEW_DB first')
                output = knowledge_compile.compile_file(db, args)
            elif args.operation in ('migrate', 'snapshot'):
                output = store.copy_registry(db, args.output, namespace, migrate=args.operation == 'migrate')
            else:
                if not version:
                    if args.operation != 'apply':
                        raise ValueError('Empty registry: apply a manifest first')
                    store.initialize(db)
                if version == 1:
                    v2_only = ('namespaces', 'history', 'proposals', 'mentions', 'signatures', 'alignments',
                               'align', 'rate-proof', 'relationships')
                    scoped = args.operation in ('entity', 'suggest') and args.doc is not None
                    if writing or namespace != 'default' or args.operation in v2_only or scoped:
                        raise ValueError('Read-only v1 registry: migrate --output NEW_DB before using v2 features')
                else:
                    store.bind(db, namespace)
                output = execute(db, args)
    except (OSError, ValueError, sqlite3.Error, OverflowError) as exc:
        print(f'knowledge: {exc}', file=sys.stderr)
        return 1
    print(output if isinstance(output, str) else json.dumps(output, ensure_ascii=False))
    return int(args.operation == 'compile' and output['validation'] == 'failed')


def register(sub: Any) -> None:
    from freehand import knowledge_compile, knowledge_workbench

    cmd = sub.add_parser('knowledge', help='link document citations to stable entities, concepts and K facts')
    cmd.add_argument('--db', type=Path, required=True, help='dedicated local registry, not a kf or artifact database')
    cmd.add_argument('--namespace', default='default', help='isolated K module and entity scope')
    cmd.set_defaults(func=run)
    actions = cmd.add_subparsers(dest='operation', required=True)
    knowledge_compile.register(actions)
    knowledge_workbench.register(actions)
    actions.add_parser('namespaces', help='list isolated namespaces and K modules')
    history = actions.add_parser('history', help='show changes and decision history in this namespace')
    for name, detail in [('migrate', 'copy a v1 or v2 registry to a new v3 file'),
                         ('snapshot', 'back up the entire registry into a new file')]:
        actions.add_parser(name, help=detail).add_argument('--output', type=Path, required=True)
    scan = actions.add_parser('discover', help='queue possible entity aliases from one registered source')
    scan.add_argument('--doc', required=True)
    scan.add_argument('--ir', type=Path, help='also require reproducible D-IR from this namespace and source')
    scan.add_argument('--dry-run', action='store_true', help='preview candidates without saving proposals')
    manual = actions.add_parser('propose', help='submit a source-backed alias for review')
    for option in ('doc', 'entity', 'alias', 'quote', 'actor', 'reason'):
        manual.add_argument('--' + option, required=True)
    manual.add_argument('--page', type=int, required=True)
    manual.add_argument('--dry-run', action='store_true')
    evidence = actions.add_parser('mentions', help='list all source mentions for one alias proposal')
    evidence.add_argument('id', type=int)
    proposals = actions.add_parser('proposals', help='list pending alias suggestions and source evidence')
    proposals.add_argument('--doc')
    proposals.add_argument('--history', action='store_true', help='include decisions and superseded proposals')
    edges = actions.add_parser('relationships', help='inspect typed, source-bound entity evidence, not K facts')
    edges.add_argument('--doc')
    edges.add_argument('--revision', type=int, help='with --doc, inspect this specific revision')
    edges.add_argument('--message', help='source mail ordinal, not an authenticated message identifier')
    edges.add_argument('--entity', help='@id of either endpoint at the time of discovery')
    edges.add_argument('--name', help='literal name of either endpoint')
    edges.add_argument('--relation', help='filter by relationship type')
    edges.add_argument('--history', action='store_true', help='also show observations on superseded revisions')
    sigs = actions.add_parser('signatures', help='definition signatures by source and revision')
    sigs.add_argument('--doc')
    sigs.add_argument('--concept')
    sigs.add_argument('--history', action='store_true')
    pairs = actions.add_parser('alignments', help='list reviewed and proposed concept comparisons')
    pairs.add_argument('--history', action='store_true')
    pairs.add_argument('--concept')
    pairs.add_argument('--status', choices=('pending', 'accepted', 'rejected'))
    pairs.add_argument('--html', action='store_true', help='offline side-by-side report, all results')
    compare = actions.add_parser('align', help='compare signatures, oriented from smaller ID to larger ID')
    compare.add_argument('left', type=int)
    compare.add_argument('right', type=int, nargs='?', help='omit to match the same measure or concept')
    compare.add_argument('--queue', action='store_true', help='save all matching pairs for review (not just one page)')
    proof = actions.add_parser('rate-proof', help='emit conversion.k for kf verify; expects an alignment ID')
    proof.add_argument('id', type=int)
    for name, subject in [('review', 'alias'), ('review-alignment', 'concept comparison')]:
        review = actions.add_parser(name, help=f'decide or reopen one {subject} proposal explicitly')
        review.add_argument('id', type=int)
        review.add_argument('action', choices=['accept', 'reject', 'reopen'])
        review.add_argument('--version', type=int, required=True)
        review.add_argument('--actor', required=True)
        review.add_argument('--reason', required=True)
    p = actions.add_parser('apply', help='atomically import a reviewed JSON manifest (see docs/knowledge.md)')
    p.add_argument('manifest', type=Path)
    p.add_argument('--dry-run', action='store_true', help='validate without committing registry changes')
    for kind in ('entity', 'concept'):
        p = actions.add_parser(kind, help=f'list {kind} IDs or look up an alias or @id')
        p.add_argument('name', nargs='?')
        if kind == 'entity':
            p.add_argument('--doc', help='only include local names from this current document')
    docs = actions.add_parser('documents', help='list document revisions and hashes')
    lookup = actions.add_parser('find', help='filter citations by entity, concept, K declaration or source')
    inspect = actions.add_parser('inspect', help='match a file to known revisions by hash, path or document ID')
    inspect.add_argument('file', type=Path)
    inspect.add_argument('--doc', help='also show the current revision of this document ID')
    preview = actions.add_parser('suggest', help='find candidate aliases on pages without binding them')
    preview.add_argument('file', type=Path)
    preview.add_argument('--doc', help='also check local names if the current source digest matches')
    page = actions.add_parser('source', help='print one original page for kf quotes, checking the document digest')
    page.add_argument('--doc', required=True)
    page.add_argument('--revision', type=int)
    page.add_argument('--page', type=int, required=True)
    for p in (docs, lookup):
        p.add_argument('--history', action='store_true', help='include superseded revisions')
    for p in (docs, lookup, preview, inspect, history, proposals, evidence, edges, sigs, pairs, compare):
        p.add_argument('--limit', type=int, default=20)
        p.add_argument('--offset', type=int, default=0)
    lookup.add_argument('--concept')
    lookup.add_argument('--declaration')
    lookup.add_argument('--page', type=int)
    lookup.add_argument('--sha256')
    export = actions.add_parser('form', help='print a kf form; retain competing values for review')
    export.add_argument('--scenario', default='Review')
    export.add_argument('--ask', action='append', default=[], metavar='ENTITY.PROPERTY')
    for p in (lookup, export):
        p.add_argument('--entity', help='alias or @id')
        p.add_argument('--doc', help='document ID')
