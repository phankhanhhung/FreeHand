"""Lossless line ownership for the document IR. A heading or table is not a K premise."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import hashlib
import re
import sqlite3
import unicodedata

from freehand.artifacts import normalized

# Bound in-memory graph construction separately from Fastpath's larger, page-oriented indexes.
MAX_LINES = 120_000
MAX_CHARS = 12_000_000
MAX_BLOCK = 8192
MAIL = re.compile(r'={3,}\s*(?:Thư|Email|Message)\s*#?(\d{1,9})\s*={3,}', re.I)
HEADERS = {'từ': 'from', 'from': 'from', 'đến': 'to', 'to': 'to', 'cc': 'cc', 'ngày giờ': 'date', 'date': 'date',
           'tiêu đề': 'subject', 'subject': 'subject', 'message-id': 'message_id', 'in-reply-to': 'in_reply_to'}
REPLY = re.compile(r'^(?:(?:re|trả lời)\s*:\s*)+', re.I)
HEADING = re.compile(r'^(chương|chapter|mục|section|điều|article)\s+([0-9]{1,5}[a-z]?|[ivxlcdm]+)(?=[.:\s]|$)', re.I)
LEVELS = {'chương': 'chapter', 'chapter': 'chapter', 'mục': 'section', 'section': 'section',
          'điều': 'article', 'article': 'article'}
NUMBER = re.compile(r'^(\d{1,4}(?:\.\d{1,4}){1,6})(?:[.):])?(?:\s|$)')
INTEGER = re.compile(r'^(\d{1,3})[.)]\s+')
POINT = re.compile(r'^(?:\(([a-zđ])\)|([a-zđ])\))\s+', re.I)
BULLET = re.compile(r'^(?:[-–•▪*]|\d{1,3}[.)])\s+')
REFERENCE = re.compile(r'\b(điều|khoản|article|clause)\s+(\d{1,4}(?:\.\d{1,4}){0,6})(?![\w]|\.\d)', re.I)
# Recover a constrained whitespace table only when its date column labels AND row grammar are recognizable.
DATE_HEAD = re.compile(r'(\w+)\s+(Start date)\s+(End date)\s+(\w+)\s+(\w+)\s+(\w+)', re.I)
DATE_ROW = re.compile(r'(\S+)\s+(\d{4}-\d\d-\d\d)\s+(\d{4}-\d\d-\d\d)\s+(\d+)\s+(\d+)\s+(\d+(?:\.\d+)?%)')
SCALAR = re.compile(r'[^:=]+:[^:=]+=\s*\S+')
FORWARD = re.compile(r'^(?:[- ]*(?:original message|forwarded message|thư được chuyển tiếp)[- :]*|On .+ wrote:)$',
                     re.I)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def lines(index: sqlite3.Connection):
    pages, size = index.execute('SELECT count(*), coalesce(sum(length(text)), 0) FROM pages').fetchone()
    if size > MAX_CHARS:
        raise ValueError('Extract at most 12 million indexed characters per document; split the source first')
    result, blank = [], []
    for page, body in index.execute('SELECT page,text FROM pages ORDER BY page'):
        if not body.strip():
            blank.append(page)
        if body.count('\n') > MAX_LINES or body.count('\r') > MAX_LINES:
            raise ValueError('Too many physical lines in this source')
        for n, raw in enumerate(body.splitlines(), 1):
            if len(result) >= MAX_LINES:
                raise ValueError('Too many physical lines in this source')
            result.append((page, n, raw))
    return result, dict(pages=pages, blank_pages=blank, nonblank_lines=sum(bool(r.strip()) for _, _, r in result))


def append_line(block: dict, line: tuple) -> None:
    page, n, raw = line
    spans = block['spans']
    block['text'] += ('\n' if spans else '') + raw
    if spans and spans[-1]['page'] == page and spans[-1]['end'] + 1 == n:
        spans[-1]['end'] = n
    else:
        spans.append(dict(page=page, start=n, end=n))


def field(line: str):
    name, colon, value = line.partition(':')
    return (HEADERS.get(normalized(name)), value.strip()) if colon else (None, '')


def message_info(block: dict) -> None:
    fields, warnings = {}, block['warnings']
    for raw in block['text'].splitlines()[1:]:
        key, value = field(raw)
        if key in fields:
            warnings.append('duplicate_' + key)
        else:
            fields[key] = value
    for key in ('from', 'to', 'subject', 'date'):
        if not fields.get(key):
            warnings.append('missing_' + key)
    if 'duplicate_from' not in warnings and fields.get('from'):
        sender = re.fullmatch(r'([^<>;]+?)\s*<([^<>\s;@]+@[^<>\s;@]+)>', fields['from'])
        if sender:
            fields.update(name=sender[1].strip(' "'), address=sender[2])
        else:
            warnings.append('unparsed_sender')
    if fields.get('date') and 'duplicate_date' not in warnings:
        for pattern in ('%d/%m/%Y %H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M'):
            try:
                fields['sent'] = datetime.strptime(fields['date'], pattern).isoformat(timespec='minutes')
                break
            except ValueError:
                pass
        else:
            warnings.append('unparsed_date')
    block['headers'] = fields


def link_messages(messages: list[dict]) -> None:
    ids, subjects = defaultdict(list), defaultdict(list)
    by_id = {b['id']: b for b in messages}
    for block in messages:
        fields = block['headers']
        if mid := fields.get('message_id'):
            ids[mid].append(block['id'])
    for block in messages:
        fields = block['headers']
        subject = fields.get('subject', '')
        key = normalized(REPLY.sub('', subject))
        reply = fields.get('in_reply_to')
        warnings = block['warnings']
        if len(ids.get(fields.get('message_id'), ())) > 1:
            warnings.append('duplicate_message_id')
        if reply or REPLY.match(subject):
            candidates = ids.get(reply, []) if reply else subjects[key]
            via = 'in_reply_to' if reply else 'subject_only'
            target = None
            if (len(candidates) == 1 and candidates[0] != block['id'] and 'duplicate_in_reply_to' not in warnings
                    and 'duplicate_subject' not in warnings):
                duplicate = 'duplicate_message_id' if reply else 'duplicate_subject'
                if duplicate not in by_id[candidates[0]]['warnings']:
                    target = candidates[0]
            if not target:
                warnings.append('ambiguous_reply' if candidates else 'missing_reply')
            block['reply'] = dict(via=via, candidate=target)
        if key:
            subjects[key].append(block['id'])


def parse_cells(raw: str):
    s = raw.strip(' ')
    if '|' in s and '\t' in s:
        return 'mixed', []
    if '|' in s:
        parts = s.removeprefix('|').removesuffix('|').split('|')
        return 'pipe', [v.strip() for v in parts]
    if '\t' in s:
        return 'tsv', [v.strip() for v in s.split('\t')]
    if match := DATE_HEAD.fullmatch(s):
        return 'date_series', list(match.groups())
    return None, []


class Outline:
    def __init__(self):
        self.nodes = []
        self.stack = {}
        self.mail = None
        self.header = None
        self.forwarded = False
        self.joinable = False

    def add(self, kind, row, *, parent=None, **attributes):
        page, n, _ = row
        if parent is None and self.stack:
            parent = next(reversed(self.stack.values()))['id']
        obj = dict(id=f'{page}:{n}', kind=kind, parent=parent, text='', spans=[], warnings=[], **attributes)
        if self.mail is not None and kind != 'message':
            obj['message'] = self.mail['id']
        self.nodes.append(obj)
        append_line(obj, row)
        self.joinable = kind in ('paragraph', 'clause', 'point', 'item')
        return obj

    def heading(self, kind, row, label, rank):
        for level in list(self.stack):
            if level >= rank:
                del self.stack[level]
        obj = self.add(kind, row, label=label)
        self.stack[rank] = obj
        return obj

    def table(self, row) -> bool:
        raw = row[2]
        layout, cells = parse_cells(raw)
        head = self.header
        if head and head['layout'] == 'date_series' and (match := DATE_ROW.fullmatch(raw.strip())):
            layout, cells = 'date_series', list(match.groups())
        if not layout:
            self.header = None
            return False
        if head and head['layout'] == layout and (layout != 'date_series' or DATE_ROW.fullmatch(raw.strip())):
            divider = cells and all(re.fullmatch(r':?-{3,}:?', c) for c in cells)
            item = self.add('table_divider' if divider else 'table_row', row, parent=head['id'], cells=cells)
            if len(cells) != len(head['columns']) or not all(cells) or head['warnings']:
                item['warnings'].append('table_shape')
            return True
        self.header = head = self.add('table_header', row, layout=layout, columns=cells)
        if (len(cells) < 2 or len(set(map(normalized, cells))) != len(cells) or
                not all(c and any(ch.isalpha() for ch in c) for c in cells)):
            head['warnings'].append('uncertain_header')
        return True

    def legal(self, row, s) -> bool:
        if m := HEADING.match(s):
            kind = LEVELS[m[1].lower()]
            self.heading(kind, row, m[2], {'chapter': 1, 'section': 2, 'article': 3}[kind])
            return True
        m = NUMBER.match(s)
        if m and (3 in self.stack or s[len(m[1]):].startswith(('.', ')', ':'))):
            label = m[1]
            rank = 3 + label.count('.')
            obj = self.heading('clause', row, label, rank)
            owner = self.stack.get(rank-1)
            if not owner or owner.get('label') != label.rsplit('.', 1)[0]:
                obj['warnings'].append('missing_clause_parent')
                obj['parent'] = None
            return True
        if 3 in self.stack and (m := INTEGER.match(s)):
            self.heading('clause', row, self.stack[3]['label'] + '.' + m[1], 4)
            return True
        if m := POINT.match(s):
            self.heading('point', row, (m[1] or m[2]).casefold(), 20)
            return True
        return False

    def body(self, row, s):
        if self.mail and FORWARD.fullmatch(s):
            self.forwarded = True
        if s.startswith('>') or self.forwarded:
            self.header = None
            self.add('quotation', row)
            return
        if self.table(row):
            return
        if self.mail is None and self.legal(row, s):
            return
        if BULLET.match(s):
            self.add('item', row)
            return
        if s.startswith('#') or (s.isupper() and len(s) < 200 and ':' not in s and '=' not in s):
            self.add('heading', row)
            return
        if SCALAR.fullmatch(s) or re.match(r'^(?:if|nếu)\s+', s, re.I) and '=' in s:
            self.add('statement', row)
            return
        if self.joinable:
            prev = self.nodes[-1]
            prior = prev['text'].rstrip()
            gap = row[0] - prev['spans'][-1]['page']
            # Line wraps can cross one page, never a blank page, message, list element or new heading.
            if (gap <= 1 and len(prev['text']) + len(row[2]) < MAX_BLOCK
                    and not prior.endswith(('.', '!', '?', ';', ':'))
                    and not prior.isnumeric() and not s[0].isdigit() and not s.startswith(('✓', '□'))
                    and (s[0].islower() or prior.endswith(('-', '(', ' và', ' and')))):
                append_line(prev, row)
                return
        self.add('paragraph', row)

    def parse(self, source):
        i = 0
        while i < len(source):
            row = source[i]
            i += 1
            s = unicodedata.normalize('NFC', row[2].strip())
            if not s or len(row[2]) > MAX_BLOCK:
                self.header = None
                self.joinable = False
                if s:
                    self.add('opaque', row)['warnings'].append('long_line')
                continue
            match = MAIL.fullmatch(s)
            if match:
                self.header = self.mail = None
                self.stack.clear()
                self.forwarded = False
                self.mail = self.heading('message', row, match[1], 0)
                while i < len(source) and len(self.mail['text']) + len(source[i][2]) < MAX_BLOCK:
                    if not field(source[i][2])[0]:
                        break
                    append_line(self.mail, source[i])
                    i += 1
                message_info(self.mail)
            else:
                self.body(row, s)
        # A lone pipe in prose is not enough evidence of a table.
        for j, node in enumerate(self.nodes):
            if node['kind'] == 'table_header' and (j + 1 == len(self.nodes) or
                                                   self.nodes[j+1]['parent'] != node['id']):
                if not node['warnings']:
                    node['kind'] = 'paragraph'
                    del node['columns'], node['layout']
                else:
                    node['warnings'].append('missing_rows')
        return self.nodes


def resolve(nodes: list[dict]) -> None:
    labels, messages = defaultdict(list), []
    for node in nodes:
        node['sha256'] = digest(node['text'])
        if node['kind'] in ('clause', 'article', 'message'):
            labels[node['kind'], node['label']].append(node['id'])
        if node['kind'] == 'message':
            messages.append(node)
    link_messages(messages)
    for node in nodes:
        kind = node['kind']
        if (kind, node.get('label')) in labels and len(labels[kind, node['label']]) > 1:
            node['warnings'].append('duplicate_label')
        if kind in ('message', 'opaque', 'quotation', 'table_header', 'table_row'):
            continue
        for match in REFERENCE.finditer(node['text']):
            if kind == 'article' and not node['text'][:match.start()].strip():
                continue
            typ = 'article' if match[1].lower() in ('điều', 'article') else 'clause'
            targets = labels.get((typ, match[2]), [])
            target = targets[0] if len(targets) == 1 else None
            node.setdefault('references', []).append(dict(quote=match[0], label=match[2], target=target))
            if not target:
                node['warnings'].append('ambiguous_reference' if targets else 'missing_reference')


def parse(index: sqlite3.Connection) -> tuple[list[dict], dict]:
    source, stats = lines(index)
    nodes = Outline().parse(source)
    resolve(nodes)
    # Enforce conservation of physical nonblank lines independently of the grouping rules.
    consumed = ((p['page'], n) for node in nodes for p in node['spans'] for n in range(p['start'], p['end']+1))
    for page, n, raw in source:
        if raw.strip() and next(consumed, None) != (page, n):
            raise ValueError('Internal document coverage mismatch')
    if next(consumed, None) is not None:
        raise ValueError('Duplicate document line')
    return nodes, stats
