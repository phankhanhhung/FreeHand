"""Small, opt-in projection from verified D-IR observations to the existing draft compiler."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from freehand import knowledge
from freehand.artifacts import normalized
from freehand.document_semantics import unsafe_observation

INTEGER = re.compile(r'0|[1-9][0-9]{0,17}')


def identifier(value, field):
    return knowledge.text(value, field, '@' + knowledge.NAME)


def observation(entity, concept, literal):
    # Thousands separators, local decimal marks and units require interpretation, not normalization.
    if not INTEGER.fullmatch(literal):
        raise ValueError('Expected a plain unsigned integer, without separators or units')
    return dict(entity=identifier(entity, 'entity ID'), concept=identifier(concept, 'concept ID'), value=literal)


class Projection:
    def __init__(self, ir):
        self.nodes = {b['id']: b for b in ir['blocks']}
        self.rows = defaultdict(list)
        self.counts = {}
        for b in ir['blocks']:
            if b['kind'] == 'table_row':
                self.rows[b['parent']].append(b)

    def table(self, node, spec):
        knowledge.check_keys(spec, 'header key entity columns')
        header = self.nodes[node['parent']]
        labels = header['columns']
        if spec.get('header') != header['id'] or header['warnings']:
            raise ValueError('Expected exact D-IR header ID')
        key, columns = spec.get('key'), spec.get('columns')
        if not isinstance(key, dict) or len(key) != 1 or not isinstance(columns, dict) or not columns:
            raise ValueError('Specify a single row key and a nonempty column mapping')
        name, expected = next(iter(key.items()))
        if name not in labels or name in columns or columns.keys() - set(labels):
            raise ValueError('Use exact column names and keep the key separate')
        if any(unsafe_observation(c) for c in node['cells']) or any(unsafe_observation(c) for c in columns):
            raise ValueError('Do not project draft, estimated or proposed table values')
        index = labels.index(name)
        cache = (header['id'], index)
        if cache not in self.counts:
            # The requested spelling must be exact, but equivalent row labels make the selection ambiguous.
            self.counts[cache] = Counter(normalized(r['cells'][index]) for r in self.rows[header['id']]
                                         if len(r['cells']) > index)
        if node['cells'][index] != expected or self.counts[cache][normalized(expected)] != 1:
            raise ValueError('Row key must select this row uniquely')
        facts = [observation(spec.get('entity'), ref, node['cells'][labels.index(column)])
                 for column, ref in columns.items()]
        if len({f['concept'] for f in facts}) != len(facts):
            raise ValueError('Map each column to a distinct concept')
        return facts

    def project(self, row, spec, automatic):
        node = self.nodes.get(row['id'])
        if (not node or node['warnings'] or 'message' in node or node['text'] != row['text']
                or len(node.get('candidates', ())) != 1):
            raise ValueError('Expected one supported, unambiguous D-IR observation outside email')
        item, = node['candidates']
        a, b = (item['span'][k] for k in ('start', 'end'))
        if (item['context'] != 'direct' or item.get('qualifier_blocks') or node['text'][:a].strip()
                or node['text'][b:].strip()):
            raise ValueError('Expected one whole, directly stated D-IR observation')
        row['candidate'] = item['id']
        if item['kind'] == 'table_record':
            facts = self.table(node, spec)
        elif item['kind'] == 'labelled_integer':
            knowledge.check_keys(spec, 'label entity concept')
            label = self.nodes[item['label']]
            if spec.get('label') != label['text'].strip():
                raise ValueError('Expected exact preceding label')
            row['quote_context'] = label['text']
            facts = [observation(spec.get('entity'), spec.get('concept'), node['text'].strip())]
        elif node['kind'] == 'statement' and item['kind'] in ('statement', 'rule'):
            # Opting into a complete source statement invokes the same bounded grammar, not a supplied K string.
            if spec != {'parse': item['kind']} or not (parsed := automatic(row)):
                raise ValueError('Expected explicit parse of a supported source statement')
            return parsed
        else:
            raise ValueError('Unsupported D-IR interpretation; leave it pending for review')
        return {'facts': facts}
