"""Reproducible, source-bound document IR, separate from the registry and from K-IR."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any

from freehand import artifacts, document_structure as structure, knowledge

FORMAT = 'freehand.document-ir/1'
EXTRACTOR = 2
MAX_BYTES = 96_000_000


def identity(doc: str, namespace: str, digest: str) -> dict:
    return dict(doc=knowledge.text(doc, 'document ID', r'[\w.-]+'),
                namespace=knowledge.text(namespace, 'namespace', r'[\w.-]+'), sha256=digest)


def build(index: sqlite3.Connection, source: dict) -> dict:
    from freehand import document_semantics
    blocks, stats = structure.parse(index)
    document_semantics.annotate(blocks)
    kinds = Counter(b['kind'] for b in blocks)
    warnings = Counter(w for b in blocks for w in b['warnings'])
    candidates = Counter(c['kind'] for b in blocks for c in b.get('candidates', []))
    contexts = Counter(c['context'] for b in blocks for c in b.get('candidates', []))
    stats.update(semantic_contexts=dict(contexts), blocks=len(blocks), kinds=dict(kinds), warnings=dict(warnings),
                 candidates=dict(candidates),
                 blocks_without_candidates=sum(not b.get('candidates') for b in blocks),
                 subject_replies=sum(b.get('reply', {}).get('via') == 'subject_only' for b in blocks))
    return dict(format=FORMAT, extractor=EXTRACTOR, **source, summary=stats, blocks=blocks)


def encode(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def fingerprint(ir: dict) -> str:
    return structure.digest(encode(ir))


def validate(index: sqlite3.Connection, source: dict, path: Path) -> dict:
    """Only the current extractor's entire output is a valid machine layer. No self-supplied checksums or paths."""
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Expected a D-IR JSON file up to 96 MB')
    try:
        data = knowledge.read_manifest(path)
        if data.get('format') != FORMAT or data.get('extractor') != EXTRACTOR:
            raise ValueError('Unsupported D-IR format or extractor version; extract again')
        if any(data.get(key) != value for key, value in source.items()):
            raise ValueError('D-IR must match source SHA-256, doc ID and namespace')
        received = fingerprint(data)
    except RecursionError as e:
        raise ValueError('Invalid D-IR nesting') from e
    del data
    expected = build(index, source)
    if fingerprint(expected) != received:
        raise ValueError('D-IR does not reproduce from source; keep annotations separate and extract again')
    return expected


def locate(ir: dict, key: str) -> dict:
    if not key or ':' not in key:
        raise ValueError('Use --line PAGE:LINE')
    lookup = {b['id']: b for b in ir['blocks']}
    page, line = map(int, key.split(':'))
    for block in lookup.values():
        if any(s['page'] == page and s['start'] <= line <= s['end'] for s in block['spans']):
            ancestors = []
            parent = block['parent']
            while parent is not None:
                ancestors.append(lookup[parent])
                parent = lookup[parent]['parent']
            return {'block': block, 'ancestors': ancestors[::-1]}
    raise ValueError('No nonblank line at that location')


def save(path: Path, data: dict) -> None:
    raw = (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise ValueError('Output exceeds 96 MB; split the source first')
    # Contains full local evidence. Never truncate the original, an existing draft, or a symlink.
    with open(path, 'xb', opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
        stream.write(raw)


def review(args, ir, index):
    from freehand import document_audit, document_lint
    selected = locate(ir, args.line)['block'] if args.line else None
    other_args = (args.rules, args.rules_doc, args.rules_ir)
    if args.kf and not args.k_out:
        raise ValueError('Use --kf only with --k-out')
    if all(value is None for value in other_args) and not args.k_out:
        report = dict(format='freehand.document-lint/1', published=False, source=document_audit.source(ir),
                      findings=document_lint.inspect(ir['blocks'], selected), gaps=document_audit.gaps(ir))
        counts = dict(findings=len(report['findings']))
    elif all(other_args):
        with artifacts.open_index(args.rules) as (other, sha, _):
            rules = validate(other, identity(args.rules_doc, args.namespace, sha), args.rules_ir)
            report = document_audit.audit(ir, rules, selected)
            report['rule_findings'] = document_lint.inspect(rules['blocks'])
            if args.k_out:
                from freehand.document_screen import compile_screen
                return compile_screen(args, report, ir, rules, index, other)
        counts = dict(approvals=len(report['approvals']), corrections=len(report['corrections']))
    else:
        raise ValueError('Supply --rules, --rules-doc and --rules-ir together for an email/contract audit')
    if not args.out:
        return report
    save(args.out, report)
    return dict(**identity(ir['doc'], ir['namespace'], ir['sha256']), out=str(args.out), **counts, published=False)


def execute(args: argparse.Namespace) -> dict:
    with artifacts.open_index(args.file) as (index, digest, _):
        source = identity(args.doc, args.namespace, digest)
        if args.operation == 'extract':
            ir = build(index, source)
            save(args.out, ir)
            detail = dict(out=str(args.out))
        else:
            ir = validate(index, source, args.ir)
            detail = dict(reproduced=True)
            if args.operation == 'audit':
                return review(args, ir, index)
            if args.line:
                detail.update(locate(ir, args.line))
    return dict(**source, format=FORMAT, extractor=EXTRACTOR, ir_sha256=fingerprint(ir), summary=ir['summary'],
                published=False, **detail)


def run(args: argparse.Namespace) -> int:
    try:
        result = execute(args)
    except (ValueError, OSError, OverflowError, sqlite3.Error) as exc:
        print(f'document: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def register(sub: Any) -> None:
    cmd = sub.add_parser('document', help='structure and check document evidence locally, without publishing')
    cmd.set_defaults(func=run)
    actions = cmd.add_subparsers(dest='operation', required=True)
    extract = actions.add_parser('extract', help='extract a PDF or UTF-8 document into a private D-IR file')
    extract.add_argument('--out', type=Path, required=True, help='new JSON file; contains full source text')
    check = actions.add_parser('validate', help='rebuild and compare all blocks, references and candidates')
    audit = actions.add_parser('audit', help='check policy gaps or compare emails with roles and authority')
    audit.add_argument('--rules', type=Path, help='separate contract or policy source')
    audit.add_argument('--rules-doc')
    audit.add_argument('--rules-ir', type=Path)
    dest = audit.add_mutually_exclusive_group()
    dest.add_argument('--out', type=Path, help='new JSON report (default: stdout)')
    dest.add_argument('--k-out', type=Path, help='new K screening draft directory for one price reply at --line')
    audit.add_argument('--kf', type=Path, help='explicit local kf executable for --k-out')
    for action in (check, audit):
        action.add_argument('--ir', type=Path, required=True)
        action.add_argument('--line', help='select the block at physical PAGE:LINE after validation')
    for action in (extract, check, audit):
        action.add_argument('file', type=Path)
        action.add_argument('--namespace', default='default')
        action.add_argument('--doc', required=True)
    from freehand import document_focus
    document_focus.register(actions)
    from freehand import document_effect
    document_effect.register(actions)
