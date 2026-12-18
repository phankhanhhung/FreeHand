"""Local, non-publishing document compiler. Source text is data, never K or shell code."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import contextlib
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
from typing import Any

from freehand import artifacts, knowledge as registry, knowledge_alignment, knowledge_store

FORMAT = 1
LITERAL = r'(?:true|false|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)'
IF = re.compile(r'(?:if|nếu)\s+(.+?)\s+(?:then|thì)\s+(.+?)\.?', re.IGNORECASE)
COMPARE = re.compile(r'([^<>=!≤≥]+?)\s*(>=|<=|!=|=|<|>|≤|≥)\s*([^<>=!≤≥]+)')


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def dump(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def blocks(page: int, body: str) -> list[dict]:
    rows = []
    for line, raw in enumerate(body.splitlines(), 1):
        if not raw.strip():
            continue
        s = ' '.join(raw.split())
        if len(s) <= 1024 and IF.fullmatch(s):
            kind = 'conditional'
        elif '|' in raw or '\t' in raw:
            kind = 'table'
        elif '=' in s or ':' in s:
            kind = 'assignment'
        elif s.startswith('#') or s.isupper():
            kind = 'heading'
        else:
            kind = 'text'
        rows.append(dict(id=f'{page}:{line}', page=page, line=line, text=raw, hash=sha(raw), kind=kind))
    return rows


def old_links(db: sqlite3.Connection, doc: str, rev: int) -> list[dict]:
    # Preserve signature-only links as well as facts and rules. Symbols are local to the old manifest.
    sigs = {}
    if knowledge_alignment.installed(db):
        sql = ('SELECT page,concept,quote,body FROM concept_signatures '
               'WHERE namespace=scope() AND doc=? AND revision=?')
        sigs = {(p, c, q): json.loads(body) for p, c, q, body in db.execute(sql, (doc, rev))}
    links = []
    for row in db.execute('SELECT * FROM links WHERE doc=? AND revision=? ORDER BY rowid', (doc, rev)):
        link = {k: row[k] for k in ('page', 'quote', 'declaration', 'value') if row[k] is not None}
        link['concept'] = '@' + row['concept']
        if row['entity']:
            link['entity'] = '@' + row['entity']
            if row['symbol']:
                link['symbol'] = row['symbol']
        else:
            sig = sigs.get((row['page'], row['concept'], row['quote']))
            if sig:
                link['signature'] = sig
        links.append(link)
    return links


def locate(rows: list[dict], links: list[dict]) -> dict[str, list[dict]]:
    """Project a page citation onto line spans. Repeated quotes have no unique line location."""
    result = defaultdict(list)
    if not links:
        return result
    parts = [artifacts.normalized(row['text']) for row in rows]
    page = ' '.join(parts)
    for link in links:
        quote = artifacts.normalized(link['quote'])
        start = page.find(quote)
        if start < 0:
            raise ValueError(f"Registered quote no longer matches physical page {link['page']}; review the source")
        if page.find(quote, start + 1) >= 0:
            continue
        pos = 0
        for row, part in zip(rows, parts):
            if pos < start + len(quote) and pos + len(part) > start:
                result[row['id']].append(link)
            pos += len(part) + 1
    return result


def match(db: sqlite3.Connection, kind: str, value: str) -> dict:
    item = registry.resolve(db, kind, value.strip())
    if kind == 'concept' and not item['property']:
        raise ValueError('Expected a concept bound to a K property')
    return item


def clause(s: str) -> list[str]:
    m = COMPARE.fullmatch(s.strip())
    if not m:
        raise ValueError('Expected a single comparison')
    return [m[1].strip(), {'≥': '>=', '≤': '<='}.get(m[2], m[2]), m[3].strip()]


def automatic(row: dict) -> dict | None:
    """Accept whole records only; never propagate the preceding row's subject into unstructured prose."""
    s = row['text'].strip()
    if not s or len(s) > 1024:
        return None
    if m := IF.fullmatch(s):
        return {'laws': [{'when': [clause(m[1])], 'then': clause(m[2])}]}
    if '|' in s or '\t' in s:
        fields = s.strip('|').split('|' if '|' in s else '\t')
        if len(fields) != 3:
            return None
        entity, concept, value = (v.strip() for v in fields)
    elif m := re.fullmatch(r'([^:=]+):\s*([^:=]+?)\s*=\s*([^:=]+)', s):
        entity, concept, value = (v.strip() for v in m.groups())
    else:
        return None
    if not re.fullmatch(LITERAL, value):
        return None
    return {'facts': [dict(entity=entity, concept=concept, value=value)]}


def require_literal(quote: str, value: str) -> None:
    if not re.search(r'(?<![\w.,+\-])' + re.escape(value) + r'(?!\w|[.,]\d)', quote):
        raise ValueError(f'Quote does not contain literal {value}')


def fact(db: sqlite3.Connection, row: dict, data: dict) -> dict:
    registry.check_keys(data, 'entity concept value')
    value = registry.text(data.get('value'), 'literal', LITERAL)
    quote = ' '.join(row['text'].split())
    require_literal(quote, value)
    entity = match(db, 'entity', registry.text(data.get('entity'), 'entity'))
    concept = match(db, 'concept', registry.text(data.get('concept'), 'concept'))
    link = dict(page=row['page'], quote=quote, entity='@' + entity['id'], concept='@' + concept['id'], value=value)
    registry.binding(db, link, {})
    return link


def law(db: sqlite3.Connection, row: dict, spec: dict, n: int, scope_key: str) -> tuple[dict, str]:
    registry.check_keys(spec, 'when then normally')
    conditions = registry.items(spec, 'when')
    default = spec.get('normally', False)
    if type(default) is not bool or not conditions:
        raise ValueError('A rule needs conditions and an optional boolean normally flag')
    types = set()
    parts = []
    for cmp in [*conditions, spec.get('then')]:
        if not isinstance(cmp, list) or len(cmp) != 3 or not all(isinstance(v, str) for v in cmp):
            raise ValueError('Expected [concept, operator, literal or concept]')
        lhs, op, rhs = cmp
        if op not in ('=', '!=', '>=', '<=', '<', '>'):
            raise ValueError('Unknown operator')
        left = match(db, 'concept', lhs)
        types.add(left['k_type'])
        if re.fullmatch(LITERAL, rhs):
            if rhs not in ('true', 'false'):
                require_literal(row['text'], rhs)
        else:
            right = match(db, 'concept', rhs)
            types.add(right['k_type'])
            rhs = 'x.' + right['property']
        parts.append(f"x.{left['property']} {op} {rhs}")
    if len(types) != 1 or spec['then'][1] != '=':
        raise ValueError('Expected one K type and a single conclusion assignment')
    conclusion = parts.pop()
    keyword = 'normally states' if default else 'states'
    predicate = f'  for every x: {types.pop()}\n  given ' + ' and '.join(parts) + f'\n  {keyword} {conclusion}'
    name = f"Rule{row['page']}_{row['line']}_{n}_{sha(scope_key + predicate)[:16]}"
    body = f'law {name}\n{predicate}'
    link = dict(page=row['page'], quote=' '.join(row['text'].split()), concept='@' + left['id'],
                declaration='draft/' + name)
    registry.binding(db, link, {})
    return link, body


def interpret(db: sqlite3.Connection, row: dict, spec: dict, scope_key: str) -> tuple[list[dict], list[str]]:
    registry.check_keys(spec, 'facts laws nonformal')
    if 'nonformal' in spec:
        if len(spec) != 1:
            raise ValueError('Cannot dismiss a block while adding facts')
        row.update(status='nonformal', reason=registry.text(spec['nonformal'], 'reason'))
        return [], []
    links = [fact(db, row, f) for f in registry.items(spec, 'facts')]
    rules = []
    for n, rule in enumerate(registry.items(spec, 'laws'), 1):
        link, body = law(db, row, rule, n, scope_key)
        links.append(link)
        rules.append(body)
    if not links:
        raise ValueError('Expected a fact, law or nonformal reason')
    row.update(status='proposed', links=links)
    return links, rules


def load_plan(path: Path | None, identity: dict) -> dict:
    if not path:
        return {}
    plan = registry.read_manifest(path)
    registry.check_keys(plan, 'module namespace doc sha256 entities concepts types blocks')
    if any(plan.get(key) != value for key, value in identity.items()):
        raise ValueError('Plan must match document SHA-256, doc ID, module and namespace')
    if not isinstance(plan.get('blocks', {}), dict):
        raise ValueError('Expected a map from page:line to block interpretations')
    return plan


def schema(db: sqlite3.Connection, plan: dict, module: str) -> str:
    types = plan['types']
    if not isinstance(types, dict) or not types:
        raise ValueError('types must bind concept IDs to scalar K types')
    properties = defaultdict(list)
    for ref, value_type in types.items():
        term = match(db, 'concept', ref)
        typ = registry.text(term['k_type'], 'standalone type', registry.NAME)
        if value_type not in ('Int', 'Real', 'Bool'):
            raise ValueError('Only Int, Real and Bool are supported in generated schemas')
        properties[typ].append(f"  has {term['property']}: {value_type} fixed")
    return f'module {module}\n' + ''.join(f'\nconcept {typ}\n' + '\n'.join(props) + '\n'
                                        for typ, props in properties.items())


def make_form(db: sqlite3.Connection, module: str, links: list[dict], identity: dict, asks: list[str]) -> str:
    rows = []
    for link in links:
        if 'value' in link:
            term = match(db, 'concept', link['concept'])
            rows.append(dict(link, entity=link['entity'][1:], k_type=term['k_type'], property=term['property'],
                             doc=identity['doc'], sha256=identity['sha256'], revision='draft'))
    if not rows:
        if asks:
            raise ValueError('No entity facts to ask about')
        return ''
    return registry.render_form(rows, module, 'Review', asks)


def check(args: argparse.Namespace, module: str, output: Path, form: str, rules: list[str],
          index: sqlite3.Connection, pages: set[int]) -> dict:
    logs = []
    result = {'status': 'failed', 'checks': logs}
    if not form and not rules and not (output / f'{module}.k').exists():
        return dict(result, status='no_k')
    exe = args.kf.absolute() if args.kf else Path(__file__).parent / 'skills/kf/scripts/kf'
    flags = [str(exe), '--path', str(output)]
    if args.module_path and not args.freeze:
        flags += ['--path', str(args.module_path.absolute())]

    def run(*command: str) -> bool:
        try:
            proc = subprocess.run([*flags, *command], cwd=output, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=60, encoding='utf-8', errors='replace')
        except (OSError, subprocess.TimeoutExpired) as exc:
            logs.append(dict(step=command[0], error=str(exc)))
            return False
        logs.append(dict(step=command[0], exit_code=proc.returncode, message=(proc.stdout + proc.stderr)[:3000]))
        return proc.returncode == 0

    draft = output / 'draft.k'
    if form:
        (output / 'draft.form').write_text(form, encoding='utf-8')
        with tempfile.TemporaryDirectory(dir=output) as temp:
            source = Path(temp) / 'pages.txt'
            with source.open('w', encoding='utf-8') as stream:
                for p in sorted(pages):
                    stream.write(registry.page_text(index, p) + '\n')
            if not run('quotes', 'draft.form', '--source', str(source)):
                return result
        if not run('fill', 'draft.form', '-o', 'draft.k'):
            return result
    else:
        draft.write_text(f'module draft\nimport {module}\n', encoding='utf-8')
    with draft.open('a', encoding='utf-8') as stream:
        for rule in rules:
            stream.write('\n' + rule + '\n')
    if run('check', 'draft.k'):
        result['status'] = 'checked'
    return result


def previous(path: Path | None, identity: dict) -> dict:
    if path is None:
        return {}
    report = registry.read_manifest(path / 'report.json')
    if report.get('format') != FORMAT or any(report.get(k) != identity[k] for k in ('namespace', 'doc', 'module')):
        raise ValueError('Previous build must be from this compiler, namespace, document and module')
    rows = {}
    with (path / 'blocks.jsonl').open(encoding='utf-8') as stream:
        for r in map(json.loads, stream):
            if (not isinstance(r, dict) or not isinstance(r.get('id'), str) or r['id'] in rows
                    or not isinstance(r.get('text'), str) or sha(r['text']) != r.get('hash')):
                raise ValueError('Invalid previous block record')
            rows[r['id']] = r
    return rows


def compile_into(db: sqlite3.Connection, args: argparse.Namespace, output: Path) -> dict:
    module = registry.registry_module(db)
    if module == 'draft':
        raise ValueError('The target module cannot be named draft')
    doc = registry.text(args.doc, 'document ID', r'[\w.-]+')
    current = db.execute('SELECT * FROM documents JOIN current_docs USING(doc,revision) WHERE doc=?', (doc,)).fetchone()
    source = args.file.absolute()
    with artifacts.open_index(source) as (index, digest, _):
        identity = dict(sha256=digest, namespace=args.namespace, doc=doc, module=module)
        scope_key = json.dumps([args.namespace, doc, module])
        plan = load_plan(args.plan, identity)
        old = previous(args.previous, identity)
        supplied = plan.get('blocks', {}).copy()
        manifest = dict(module=module)
        for group, kind in [('entities', 'entity'), ('concepts', 'concept')]:
            if group in plan:
                manifest[group] = registry.items(plan, group)
                for entry in manifest[group]:
                    registry.add_term(db, kind, entry)
        if 'types' in plan:
            if args.module_path:
                raise ValueError('Use either generated types or --module-path, not both')
            (output / f'{module}.k').write_text(schema(db, plan, module), encoding='utf-8')
        same = current is not None and current['sha256'] == digest
        registered = old_links(db, doc, current['revision']) if current else []
        if current and not same:
            # In this private snapshot only: the changed source no longer supports its own accepted aliases.
            db.execute("UPDATE main.proposals SET status='pending' WHERE namespace=scope() AND doc=? "
                       "AND revision=? AND status='accepted'", (doc, current['revision']))
        # A trace link is not the body of a draft law. Rebuild these from this source or a pinned plan.
        links = [r for r in registered if not r.get('declaration', '').startswith('draft/')] if same else []
        reused = len(links)
        by_page = defaultdict(list)
        for link in links:
            by_page[link['page']].append(link)
        counts = Counter()
        kinds = Counter()
        delta = Counter()
        rules = []
        blank = []
        total_pages = 0
        with (output / 'blocks.jsonl').open('w', encoding='utf-8') as stream:
            for page, body in index.execute('SELECT page,text FROM pages ORDER BY page'):
                total_pages += 1
                rows = blocks(page, body)
                if not rows:
                    blank.append(page)
                used = locate(rows, by_page.pop(page, []))
                for row in rows:
                    key = row['id']
                    kinds[row['kind']] += 1
                    prior = old.pop(key, None)
                    unchanged = prior and prior['hash'] == row['hash'] and prior['text'] == row['text']
                    if args.previous:
                        delta['unchanged' if unchanged else 'modified' if prior else 'new'] += 1
                    if key in used:
                        row['evidence'] = used[key]
                    spec = None
                    if key in supplied:
                        spec = supplied.pop(key)
                        row['origin'] = 'plan'
                        if not isinstance(spec, dict):
                            raise ValueError(f'{key}: expected an interpretation object')
                    elif key in used:
                        row.update(status='registered_quote', origin='registry')
                    elif unchanged and prior.get('origin') == 'plan':
                        row.update(status='pending', origin='plan', reason='previous annotation needs a pinned plan')
                    elif unchanged and prior.get('origin') == 'parser' and 'interpretation' in prior:
                        # Re-run binding, literal checks and kf. Only the syntactic parse is reusable.
                        spec = prior['interpretation']
                        row.update(origin='parser', reused_parse=True)
                        delta['reused_parse'] += 1
                    else:
                        row['origin'] = 'parser'
                        try:
                            spec = automatic(row)
                        except ValueError as e:
                            row.update(status='pending', reason=str(e))
                    if spec is not None:
                        row['interpretation'] = spec
                        try:
                            new_links, new_rules = interpret(db, row, spec, scope_key)
                        except ValueError as e:
                            if row['origin'] == 'plan':
                                raise ValueError(f'{key}: {e}') from e
                            row.update(status='pending', reason=str(e))
                        else:
                            links.extend(new_links)
                            rules.extend(new_rules)
                    if 'status' not in row:
                        row.update(status='pending', reason='no safe automatic interpretation')
                    counts[row['status']] += 1
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        if by_page:
            raise ValueError('Registered citation refers to a missing physical page')
        if supplied:
            raise ValueError(f'Plan refers to missing block: {next(iter(supplied))}')
        if args.previous:
            delta['removed'] = len(old)
        links = list({json.dumps(link, sort_keys=True): link for link in links}.values())
        symbols = {r['symbol']: r['entity'] for r in links if 'symbol' in r}
        exported = [{k: v for k, v in r.items() if k != 'entity' or 'symbol' not in r} for r in links]
        document = dict(id=doc, path=str(source), sha256=digest, links=exported)
        if symbols:
            document['symbols'] = symbols
        if current:
            dump(output / 'prior-links.json', registered)
        manifest['documents'] = [document]
        dump(output / 'manifest.json', manifest)
        dump(output / 'plan.json', plan or dict(identity, blocks={}))
        form = make_form(db, module, links, identity, args.ask)
        if args.freeze:
            from freehand import knowledge_impact
            knowledge_impact.freeze_modules(output, module, args.module_path)
        checked = check(args, module, output, form, rules, index, {r['page'] for r in links if 'value' in r})
        result = dict(identity, format=FORMAT, pages=total_pages, blank_pages=blank, blocks=sum(counts.values()),
                      coverage=dict(counts), kinds=dict(kinds), delta=dict(delta), laws=len(rules),
                      fact_sources=sum('value' in r for r in links), reused_links=reused,
                      prior_revision=current['revision'] if current else None, changed=bool(current and not same),
                      validation=checked['status'], published=False)
        if args.freeze and checked['status'] == 'checked':
            exe = args.kf.absolute() if args.kf else knowledge_impact.LAUNCHER
            result['impact_sha256'] = knowledge_impact.record(db, output, identity, links, exe)
        dump(output / 'report.json', dict(result, checks=checked['checks']))
        return result


def compile_file(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    out = args.out.absolute()
    if out.exists():
        raise ValueError('Choose a new output directory')
    # Never put source-derived bindings into the live registry, even temporarily.
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, contextlib.closing(sqlite3.connect(':memory:')) as sandbox:
        sandbox.row_factory = sqlite3.Row
        db.backup(sandbox)
        sandbox.execute('PRAGMA foreign_keys=ON')
        if not knowledge_store.schema_version(sandbox):
            knowledge_store.initialize(sandbox)
        knowledge_store.bind(sandbox, args.namespace)
        if args.module:
            module = registry.text(args.module, 'module', registry.QUALIFIED)
            sandbox.execute('INSERT OR IGNORE INTO main.namespaces VALUES(scope(),?)', (module,))
            if registry.registry_module(sandbox) != module:
                raise ValueError('Module does not match the selected namespace')
        staging = Path(tmp) / 'output'
        staging.mkdir(mode=0o700)
        result = compile_into(sandbox, args, staging)
        # Use mkdir as an exclusive claim; never replace a user directory or symlink.
        out.mkdir(mode=0o700)
        for f in staging.iterdir():
            f.rename(out / f.name)
    return dict(result, out=str(out))


def register(actions: Any) -> None:
    cmd = actions.add_parser('compile', help='compile a PDF or text snapshot into a K draft for review, never publish')
    cmd.add_argument('file', type=Path)
    cmd.add_argument('--doc', required=True)
    cmd.add_argument('--out', type=Path, required=True, help='new private build directory')
    cmd.add_argument('--module', help='target K module for a new registry (preview in memory)')
    cmd.add_argument('--module-path', type=Path, help='directory containing existing K modules')
    cmd.add_argument('--plan', type=Path, help='trusted, source-pinned JSON annotations')
    cmd.add_argument('--freeze', action='store_true', help='capture local K imports and an index for freehand impact')
    cmd.add_argument('--previous', type=Path, help='trusted previous build for line deltas and parse reuse')
    cmd.add_argument('--ask', action='append', default=[], metavar='ENTITY.PROPERTY')
    cmd.add_argument('--kf', type=Path, help='explicit local kf executable instead of the bundled launcher')
