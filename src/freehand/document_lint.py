"""Find local witnesses in the supported grammar, without assuming a complete policy or running K."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import operator
import re

from freehand.artifacts import normalized
from freehand.document_semantics import PREFIX
from freehand.knowledge_compile import automatic

TEST = {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge,
        '=': operator.eq, '!=': operator.ne}
TERM = r'[\w][\w ]{0,79}'
DEFINITION = re.compile(rf'({TERM}?) (?:nghĩa là|được hiểu là) ({TERM})\.?', re.I)


def cycles(definitions):
    # Follow only single-target definitions. Duplicate meanings need disambiguation before resolving a cycle.
    edges = {key: values[0] for key, values in definitions.items() if len(values) == 1}
    visited = set()
    for first in edges:
        node, positions, path = first, {}, []
        while node in edges and node not in visited:
            visited.add(node)
            positions[node] = len(path)
            path.append(edges[node][1])
            node = edges[node][0]
        if node in positions:
            yield dict(code='definition_cycle', blocks=path[positions[node]:])


def threshold(block):
    text = block['text'].strip()
    if len(text) > 1024 or block['kind'] != 'statement':
        return None
    try:
        parsed = automatic(block)
    except ValueError:
        return None
    if not parsed or 'laws' not in parsed:
        return None
    law, = parsed['laws']
    name, op, number = law['when'][0]
    result, assign, value = law['then']
    if (assign != '=' or value not in ('true', 'false') or not re.fullmatch(TERM, name)
            or not re.fullmatch(TERM, result) or not re.fullmatch(r'-?[0-9]{1,18}(?:\.[0-9]{1,12})?', number)):
        return None
    return (block['parent'], name, result), (op, Decimal(number), value, block['id'])


def boundaries(groups):
    for (_, name, result), rules in groups.items():
        if len(rules) < 2:
            continue
        # Bound pairwise checking even when an entire document consists of tests on a single property.
        if len(rules) > 256:
            yield dict(code='threshold_group_too_large', property=result, blocks=[r[3] for r in rules])
            continue
        for point in sorted({r[1] for r in rules}):
            active = [r for r in rules if TEST[r[0]](point, r[1])]
            sides = {r[0] for r in rules if r[1] == point}
            if len({r[2] for r in active}) > 1:
                code = 'threshold_conflict'
                relevant = active
            elif not active and {'<', '>'} <= sides:
                code = 'threshold_gap'
                relevant = [r for r in rules if r[1] == point]
            else:
                continue
            yield dict(code=code, property=result, witness={name: str(point)}, blocks=[r[3] for r in relevant])


def inspect(blocks, selected=None):
    findings, definitions, groups = [], defaultdict(list), defaultdict(list)
    for b in blocks:
        for code in b['warnings']:
            if code in ('ambiguous_reference', 'missing_reference', 'duplicate_label', 'missing_clause_parent'):
                findings.append(dict(code=code, blocks=[b['id']]))
        if 'message' in b or b['kind'] in ('message', 'quotation', 'opaque'):
            continue
        for c in b.get('candidates', []):
            for missing in c['missing']:
                if missing in ('calendar_definition', 'trigger', 'start_date', 'end_date'):
                    findings.append(dict(code=missing, blocks=[b['id']], candidate=c['id']))
        if b['warnings'] or len(b.get('candidates', [])) != 1:
            continue
        kind = b['candidates'][0]['kind']
        if kind == 'definition':
            text = PREFIX.sub('', normalized(b['text']))
            if m := DEFINITION.fullmatch(text):
                definitions[b['parent'], m[1]].append(((b['parent'], m[2]), b['id']))
        if kind == 'rule' and (row := threshold(b)):
            key, test = row
            groups[key].append(test)
    findings.extend(cycles(definitions))
    findings.extend(boundaries(groups))
    return [f for f in findings if not selected or selected['id'] in f['blocks']]
