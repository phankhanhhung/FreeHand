"""Optional K draft for one replayed price comparison. No legal conclusion, trust, or publish operation."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from freehand import document_ir, knowledge, knowledge_impact

# These are review criteria, not an assertion that a contract has this decision rule. No identifiers from sources.
GROUPS = {
    'Sender': ('uniqueHeaderPairs', 'listedDomains', 'namedPair'),
    'Thread': ('ordered', 'explicitReply'),
    'Scope': ('sameSegment', 'sameQuantityToken', 'compatibleUnits'),
    'Price': ('priceInBoth', 'samePriceToken'),
}
GATES = {k: k.lower() + 'Match' for k in GROUPS}
DIRECT_INPUTS = tuple(GATES.values())
GATES['Direct'] = 'directMatch'


def module() -> str:
    lines = ['module screening', '', '-- Strict textual checks only; not identity, authority or effectiveness.',
             'concept Pair']
    for field in [*(item for group in GROUPS.values() for item in group), *GATES.values()]:
        lines.append(f'  has {field}: Bool fixed')
    for label, inputs in {**GROUPS, 'Direct': DIRECT_INPUTS}.items():
        for suffix, value, op in [('Pass', 'true', ' and '), ('Fail', 'false', ' or ')]:
            condition = op.join(f'p.{name} = {value}' for name in inputs)
            lines += ['', f'law {label}{suffix}', '  for every p: Pair', '  given ' + condition,
                      f'  states p.{GATES[label]} = {value}']
    lines += ['', 'proposition RequireBothPrices', '  for every p: Pair', '  given p.directMatch = true',
              '  states p.priceInBoth = true', '  derived from DirectFail, PriceFail']
    return '\n'.join(lines) + '\n'


def citations(request, act):
    terms = [('letters', row['evidence']) for row in (request, act)]
    headers = [('letters', row['header']) for row in (request, act)]
    refs = {k: terms for k in GROUPS['Scope'] + GROUPS['Price']}
    refs.update(explicitReply=headers, ordered=headers,
                uniqueHeaderPairs=headers + [('letters', key) for key in request['price_review']['collisions']])
    refs['listedDomains'] = headers + [('rules', request['channel']['evidence'])] if request['channel'] else []
    check, = (x for x in request['checks'] if x['action'] == 'unit_price')
    roles = []
    for rule in check['rules']:
        roles.append(rule['evidence'])
        roles.extend(h['evidence'] for h in rule['holders'])
    refs['namedPair'] = headers + [('rules', key) for key in roles]
    return refs


def render(request, act, sources):
    review = request['price_review']
    lines = ['module: screening', 'kich-ban: Review', 'let pair: Pair']
    nodes = {k: {b['id']: b for b in src['blocks']} for k, src in sources.items()}
    pages, evidence = set(), {}
    for field, refs in citations(request, act).items():
        value = review['observations'][field]
        if value is None:
            continue
        notes = []
        trail = []
        for source, key in refs:
            ir = sources[source]
            block = nodes[source][key.split('#')[0]]
            if len(block['spans']) != 1:
                raise ValueError('Review multi-page evidence manually')
            page = block['spans'][0]['page']
            pages.add((source, page))
            candidate = next((c for c in block.get('candidates', ()) if c['id'] == key), None)
            quote = ' '.join((candidate or block).get('quote', block['text']).split())
            # Never let the form grammar silently split, abbreviate, or truncate a source note.
            if not quote.isprintable() or any(c in quote for c in ('"', '“', '”', '…', '...')):
                raise ValueError('Unsupported quote delimiters in evidence; review manually')
            notes.append(f'{source}@{key} p.{page} "{quote}"')
            pointer = dict(source=source, doc=ir['doc'], id=key, sha256=block['sha256'], spans=block['spans'])
            if candidate:
                pointer['span'] = candidate['span']
            trail.append(pointer)
        evidence[field] = trail
        lines.append(f'pair.{field} = {str(value).lower()} -- ' + ' '.join(notes))
    lines.extend('hoi: pair.' + k for k in ['samePriceToken', *GATES.values()])
    return '\n'.join(lines) + '\n', evidence, pages


def compile_screen(args, report, letters, rules, mail_db, rules_db):
    out = args.k_out.absolute()
    if out.exists() or out.is_symlink():
        raise ValueError('Choose a new K output directory')
    if not args.line or len(report['approvals']) != 1:
        raise ValueError('Select a single price approval with --line PAGE:LINE')
    act, = report['approvals']
    if len(act['possible_proposals']) != 1 or 'price_review' not in act['possible_proposals'][0]:
        raise ValueError('Need a single related unit price proposal; check ambiguity, message IDs and action')
    request, = act['possible_proposals']
    sources = dict(letters=letters, rules=rules)
    databases = dict(letters=mail_db, rules=rules_db)
    form, evidence, pages = render(request, act, sources)
    exe = args.kf.absolute() if args.kf else knowledge_impact.LAUNCHER
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp)
        draft = root / 'draft'
        draft.mkdir(mode=0o700)
        (draft/'screening.k').write_text(module(), encoding='utf-8')
        (draft/'draft.form').write_text(form, encoding='utf-8')
        flags = []
        for source, page in sorted(pages):
            path = root / f'{source}-{page}.txt'
            path.write_text(knowledge.page_text(databases[source], page), encoding='utf-8')
            flags.extend(['--source', str(path)])
        invoke = knowledge_impact.invoke
        checked = json.loads(invoke(exe, draft, 'quotes', 'draft.form', *flags, '--json'))
        # Bool values are judgments. kf checks their quotations, not the interpretation itself.
        if (not isinstance(checked, list) or len(checked) != len(evidence) or
                any(not isinstance(row, dict) or not isinstance(row.get('path'), str) or
                    row.get('status') != 'judgment' for row in checked) or
                {row.get('path') for row in checked} != {'pair.' + k for k in evidence}):
            raise ValueError('Expected exactly one quoted judgment per supplied observation')
        steps = dict(fill=invoke(exe, draft, 'fill', 'draft.form', '-o', 'draft.k'),
                     check=invoke(exe, draft, 'check', 'draft.k'))
        proof = json.loads(invoke(exe, draft, 'verify', 'screening.k', '-p', 'RequireBothPrices', '--json'))
        if not isinstance(proof, dict) or proof.get('verified') is not True:
            raise ValueError('K could not establish the required two-price invariant')
        result = dict(format='freehand.price-screen/1', published=False, validity='undetermined',
                      source_sha256={k: ir['sha256'] for k, ir in sources.items()},
                      ir_sha256={k: document_ir.fingerprint(ir) for k, ir in sources.items()},
                      namespace=letters['namespace'], request=request['evidence'], reply=act['evidence'],
                      judgments=len(checked), validation='checked', proposition='RequireBothPrices', verified=True)
        document_ir.save(draft/'audit.json', report)
        document_ir.save(draft/'report.json', dict(result, evidence=evidence, quotes=checked, steps=steps, proof=proof))
        draft.rename(out)
        return dict(result, out=str(out))
