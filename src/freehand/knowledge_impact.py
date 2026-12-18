"""Offline impact reports for two frozen compiler builds. Explanatory paths are not a solver slice."""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any

from freehand import knowledge as registry

FORMAT = 1
LAUNCHER = Path(__file__).parent / 'skills/kf/scripts/kf'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def imports(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        raw = line.partition('--')[0].strip()
        if re.match(r'^import\b', raw):
            m = re.fullmatch(rf'import\s+({registry.QUALIFIED})', raw)
            if not m:
                raise ValueError('Use a plain qualified module name in imports for --freeze')
            result.append(m[1])
    return result


def freeze_modules(output: Path, module: str, search: Path | None) -> None:
    # Only follow named imports, never sweep the user's module folder. Check and replay these exact bytes.
    pending, seen = [registry.text(module, 'module', registry.QUALIFIED)], set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        if name == 'draft':
            raise ValueError('draft is reserved for the compiler')
        seen.add(name)
        dest = output / f'{name}.k'
        if not dest.is_file():
            source = search / dest.name if search else None
            if not source or not source.is_file():
                raise ValueError(f'Cannot freeze {name}: supply all imported .k files under --module-path')
            dest.write_bytes(source.read_bytes())
        pending.extend(imports(dest.read_text(encoding='utf-8')))


def invoke(exe: Path, cwd: Path, *command: str, trust: bool = False) -> str:
    flags = ['--trust'] if trust else []
    try:
        proc = subprocess.run([str(exe), '--path', str(cwd), *flags, *command], cwd=cwd, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding='utf-8', errors='replace', timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f'kf {command[0]} process timed out') from exc
    if proc.returncode:
        raise ValueError(f'kf {command[0]} failed: {(proc.stderr or proc.stdout)[:2000]}')
    return proc.stdout


def properties(term: Any) -> set[str]:
    if isinstance(term, list):
        return set().union(*(properties(child) for child in term))
    if isinstance(term, dict):
        found = {term['prop']} if isinstance(term.get('prop'), str) else set()
        return found.union(*(properties(v) for v in term.values()))
    return set()


def semantic(node: Any) -> Any:
    if isinstance(node, list):
        return [semantic(v) for v in node]
    if isinstance(node, dict):
        return {k: semantic(v) for k, v in node.items() if k != 'provenance'}
    return node


def record(db: sqlite3.Connection, output: Path, identity: dict, links: list, exe: Path) -> str:
    facts, citations = defaultdict(list), defaultdict(list)
    for r in links:
        source = {k: r[k] for k in ('page', 'quote', 'concept')}
        if 'value' in r:
            prop = registry.resolve(db, 'concept', r['concept'])['property']
            facts[f"{r['entity'][1:]}.{prop}"].append(dict(source, value=r['value']))
        if 'declaration' in r:
            citations[r['declaration']].append(source)
    rules, premises, files, asks = {}, {}, {}, []
    for path in sorted(output.glob('*.k')):
        name = path.stem
        ir = json.loads(invoke(exe, output, 'ir', path.name, '--canonical'))
        if (ir.get('module') != name or ir.get('kir') != '0.1'
                or any(not (output / f'{i}.k').is_file() for i in ir['imports'])):
            raise ValueError(f'Unpinned K-IR module or unsupported version: {name}')
        files[path.name] = digest(path.read_bytes())
        for decl in ir['decls']:
            if decl.get('kind') == 'law':
                body = decl.get('content', {})
                args = body.get('args', [])
                left = args[0] if args and isinstance(args[0], dict) else {}
                # Static direction is for explanation only: equality may also be used backwards by the solver.
                simple = body.get('op') == '=' and left.get('prop')
                outputs = {left['prop']} if simple else properties(body)
                inputs = properties([decl.get('guard'), decl.get('context'), args[1:] if simple else body])
                fingerprint = json.dumps(semantic(decl), sort_keys=True, ensure_ascii=False).encode()
                rules[decl['id']] = dict(inputs=sorted(inputs), outputs=sorted(outputs), sha256=digest(fingerprint))
            if decl.get('id') == 'draft/Review':
                for premise in decl.get('premises', []):
                    lhs = premise['content']['args'][0]
                    premises[premise['id']] = f"{lhs['of']}.{lhs['prop']}"
                asks = [f"{q['target']['of']}.{q['target']['prop']}" for q in decl['queries']]
    if len(set(asks)) != len(asks):
        raise ValueError('Choose distinct --ask targets for a frozen build')
    if set(facts) != set(premises.values()):
        raise ValueError('Cannot map all frozen scenario facts to cited properties')
    with (output / 'blocks.jsonl').open(encoding='utf-8') as stream:
        lines = {r['id']: [r['hash'], r['status']] for r in map(json.loads, stream)}
    data = dict(format=FORMAT, identity=identity, files=files, facts=facts, rules=rules, rule_sources=citations,
                premises=premises, questions=asks, lines=lines)
    path = output / 'impact.json'
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return digest(path.read_bytes())


def load(folder: Path, scratch: Path) -> dict:
    report = registry.read_manifest(folder / 'report.json')
    if report.get('validation') != 'checked' or not report.get('impact_sha256'):
        raise ValueError('Expected a checked --freeze build; recompile from the original inputs')
    raw = (folder / 'impact.json').read_bytes()
    if digest(raw) != report['impact_sha256']:
        raise ValueError('Changed impact index; rebuild before comparing')
    index = json.loads(raw)
    if (not isinstance(index, dict) or index.get('format') != FORMAT
            or index.get('identity') != {k: report.get(k) for k in ('doc', 'namespace', 'module', 'sha256')}):
        raise ValueError('Impact identity or format mismatch')
    scratch.mkdir()
    files = index['files']
    if 'draft.k' not in files or f"{report['module']}.k" not in files:
        raise ValueError('Incomplete frozen module set')
    for filename, expected in files.items():
        registry.text(filename, 'frozen filename', rf'{registry.QUALIFIED}\.k')
        data = (folder / filename).read_bytes()
        if digest(data) != expected:
            raise ValueError(f'Changed frozen module: {filename}')
        if any(f'{name}.k' not in files for name in imports(data.decode('utf-8'))):
            raise ValueError('Incomplete frozen import closure')
        (scratch / filename).write_bytes(data)
    index['index_sha256'] = digest(raw)
    return index


def changes(left: dict, right: dict) -> dict:
    facts = {}
    for path in sorted(left['facts'].keys() | right['facts'].keys()):
        a, b = (d['facts'].get(path, []) for d in (left, right))
        av, bv = (sorted({r['value'] for r in rows}) for rows in (a, b))
        if av != bv or sorted(map(canonical, a)) != sorted(map(canonical, b)):
            facts[path] = dict(kind='value' if av != bv else 'citation', before=a, after=b)
    rules = {}
    all_rules = (left['rules'].keys() | right['rules'].keys()
                 | left['rule_sources'].keys() | right['rule_sources'].keys())
    for name in sorted(all_rules):
        a, b = (d['rules'].get(name) for d in (left, right))
        ac, bc = (d['rule_sources'].get(name, []) for d in (left, right))
        if a != b or sorted(map(canonical, ac)) != sorted(map(canonical, bc)):
            rules[name] = dict(kind='rule' if a != b else 'citation', before=a, after=b,
                               before_sources=ac, after_sources=bc)
    modules = {name: [left['files'].get(name), right['files'].get(name)]
               for name in sorted(left['files'].keys() | right['files'].keys()) if name != 'draft.k'
               and left['files'].get(name) != right['files'].get(name)}
    lines = {pos: [left['lines'].get(pos), right['lines'].get(pos)]
             for pos in sorted(left['lines'].keys() | right['lines'].keys())
             if left['lines'].get(pos) != right['lines'].get(pos)}
    return dict(facts=facts, rules=rules, modules=modules, lines=lines)


def canonical(x: Any) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def paths(index: dict, diff: dict) -> dict:
    # Qualify node kinds to avoid a property accidentally colliding with a query or a declaration.
    edges = defaultdict(set)
    for name, rule in index['rules'].items():
        for key in rule['inputs']:
            edges['prop:' + key].add('law:' + name)
        edges['law:' + name].update('prop:' + key for key in rule['outputs'])
    roots = set()
    for key in diff['facts'].keys() & index['facts'].keys():
        roots.add('fact:' + key)
        edges['fact:' + key].add('prop:' + key.split('.')[1])
    roots.update('law:' + name for name in diff['rules'].keys() & index['rules'].keys())
    parent = dict.fromkeys(sorted(roots))
    todo = deque(parent)
    while todo:
        node = todo.popleft()
        for other in sorted(edges[node]):
            if other not in parent:
                todo.append(other)
                parent[other] = node
    hits = {}
    for q in index['questions']:
        node = 'prop:' + q.split('.')[1]
        if node in parent:
            path = []
            while node is not None:
                path.append(node)
                node = parent[node]
            hits[q] = [*reversed(path), 'ask:' + q]
    return hits


def replay(index: dict, cwd: Path, exe: Path) -> dict:
    if not index['questions']:
        return {}
    raw = invoke(exe, cwd, 'ask', 'draft.k', '-s', 'Review', '--json', '--no-retry', trust=True).lstrip()
    results = {}
    decoder = json.JSONDecoder()
    while raw:
        item, end = decoder.raw_decode(raw)
        raw = raw[end:].lstrip()
        q = item['target']
        if q in results or item.get('scenario') != 'draft/Review':
            raise ValueError('Unexpected kf result for frozen queries')
        used = item.get('used_premises', [])
        results[q] = dict(execution=item['execution'], logical=item.get('logical'), value=item.get('value'),
                          used_facts={pid: index['premises'][pid] for pid in used if pid in index['premises']},
                          other_premises=[pid for pid in used if pid not in index['premises']],
                          engine_versions=item.get('engine_versions', {}))
    if results.keys() != set(index['questions']):
        raise ValueError('kf did not return exactly the frozen questions')
    return results


def outcome(a: dict, b: dict) -> str:
    if any(r.get('execution') != 'completed' or not r.get('logical') for r in (a, b)):
        return 'inconclusive'
    if (a['logical'], a['value']) != (b['logical'], b['value']):
        return 'changed'
    if a['logical'] in ('undetermined', 'inconsistent', 'undefined'):
        return 'same_status'
    return 'unchanged'


def compare(before: Path, after: Path, exe: Path | None) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        a_dir, b_dir = Path(tmp) / 'before', Path(tmp) / 'after'
        a, b = load(before, a_dir), load(after, b_dir)
        if any(a['identity'][k] != b['identity'][k] for k in ('doc', 'namespace', 'module')):
            raise ValueError('Builds must have the same document ID, namespace and target module')
        diff = changes(a, b)
        ap, bp = paths(a, diff), paths(b, diff)
        av, bv = (replay(a, a_dir, exe), replay(b, b_dir, exe)) if exe else ({}, {})
        questions = []
        for q in sorted(set(a['questions']) | set(b['questions'])):
            row = dict(question=q, before_candidate_path=ap.get(q), after_candidate_path=bp.get(q))
            if q not in a['questions'] or q not in b['questions']:
                row['status'] = 'added' if q in b['questions'] else 'removed'
            else:
                row['status'] = outcome(av[q], bv[q]) if exe else 'not_run'
            if exe:
                for label, result in [('before', av.get(q)), ('after', bv.get(q))]:
                    if result is not None:
                        result['used_changed_facts'] = sorted(set(result['used_facts'].values()) & diff['facts'].keys())
                        result['used_changed_rules'] = sorted(set(result['other_premises']) & diff['rules'].keys())
                    row[label] = result
                if q in av and q in bv and all(v[q]['execution'] == 'completed' for v in (av, bv)):
                    supports = [(set(v[q]['used_facts'].values()), set(v[q]['other_premises'])) for v in (av, bv)]
                    row['premise_set_changed'] = supports[0] != supports[1]
            questions.append(row)
        return dict(before=a['identity'], after=b['identity'], before_index_sha256=a['index_sha256'],
                    after_index_sha256=b['index_sha256'], changes=diff, replayed=bool(exe), questions=questions)


def run(args: argparse.Namespace) -> int:
    try:
        exe = (args.kf.absolute() if args.kf else LAUNCHER) if args.replay_reviewed else None
        result = compare(args.before, args.after, exe)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f'impact: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def register(sub: Any) -> None:
    cmd = sub.add_parser('impact', help='compare two frozen K drafts locally; preview without confirming or asking')
    cmd.add_argument('before', type=Path)
    cmd.add_argument('after', type=Path)
    cmd.add_argument('--replay-reviewed', action='store_true', help='trust reviewed K in memory and run all questions')
    cmd.add_argument('--kf', type=Path, help='trusted local kf executable for optional replay')
    cmd.set_defaults(func=run)
