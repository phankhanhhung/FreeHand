"""Local alias candidates from explicit definitions, spelling variants and contact lines.

Candidates never bind facts. Only primary names from reviewed manifests seed a scan: an
inferred spelling cannot generate a chain of proposals by way of an earlier decision.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Iterable
import hashlib
import re
import sqlite3
import unicodedata
from pathlib import Path

from freehand import artifacts
from freehand.knowledge_store import event

PARENS = re.compile(r'\(([^()\r\n]{2,100})\)')
SHORT = re.compile(r'[A-ZĐÀ-Ỹ][\w.\-]{1,16}')
MARKER = re.compile(r'(?i)^(?:sau đây (?:được )?gọi (?:tắt )?là|gọi tắt là|viết tắt(?: là)?|'
                    r'gọi là|còn gọi là|tên cũ|aka|also known as|formerly|abbreviated as)\s*:?\s+')
PARTY_ROLE = re.compile(r'(?:bên (?:[a-z0-9]|mua|bán|giao thầu|nhận thầu)|nhà thầu|chủ đầu tư|ban)', re.I)
PARTY_END = re.compile(r'[.;]\s+|,\s+(?=theo hợp đồng\b|do [^,;.]{1,70} thuê\b)', re.IGNORECASE)
EMAIL = re.compile(r'(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w{2,}(?!\w)')
TOKEN = re.compile(r'\w+')
# A correction or denial is not a positive alias. Do not infer even spelling variants on that line.
WITHHELD = re.compile(r'\b(?:đính chính|ghi sai|sai sót|thu hồi|rút lại|hủy bỏ|huỷ bỏ|không (?:nên|phải|còn|được)|'
                      r'không (?:gọi|dùng|sử dụng|viết tắt)|trong ngoặc (?:là|chỉ) mã|chưa phải|nhầm lẫn|'
                      r'ví dụ|dự thảo|not (?:called|known)|revoked)\b', re.I)
RESERVED = {'USD', 'VND', 'VNĐ', 'EUR', 'JPY', 'GBP', 'CNY', 'ISO', 'IEC', 'TCVN', 'QCVN', 'VAT', 'GTGT'}
TERM = re.compile(r'\bthuật ngữ\s+[“"]([^”"]{2,100})[”"]\s+(?:được )?dùng để chỉ\s+([^;]{2,200})$', re.I)
NAMED = re.compile(r'^([^:;()]{2,200}?) được gọi (?:tắt )?là (?:[“"]([^”"]{2,80})[”"]|([\w.-]{2,16}?))'
                   r'(?: trong (?:văn bản|hợp đồng) này)?\.?$', re.I)
INVERTED = re.compile(r'^Trong (?:hợp đồng|văn bản) này,\s*[“"]([^”"]{2,80})[”"] là ([^;()]{2,200})$', re.I)
CODE_CONTEXT = re.compile(r'^(?:[—–-]\s*)?(?:số hợp đồng|mã (?:hệ thống|hợp đồng|hồ sơ|vật tư))\b', re.I)
LAYOUT = re.compile(r'\([^()]{2,100}\)\s*[:–—-]$')


def simplified(s: str) -> str:
    s = unicodedata.normalize('NFD', s.casefold().replace('đ', 'd'))
    return ''.join(c for c in s if not unicodedata.combining(c))


def endings(s: str):
    """Try whole trailing names, never arbitrary substrings inside another word."""
    tail = s[-200:].strip().rstrip('—–-,: ').rstrip()
    for m in TOKEN.finditer(tail):
        yield artifacts.normalized(tail[m.start():])


def explicit(line: str):
    if WITHHELD.search(line):
        return
    if reverse := INVERTED.fullmatch(line):
        yield artifacts.normalized(reverse[2].strip(' .')), reverse[1].strip(), 'definition'
    # Match the whole legal name; a branch of a known company is not the company itself.
    if named := NAMED.fullmatch(line):
        if named[2] or (named[3].isupper() and SHORT.fullmatch(named[3])):
            yield artifacts.normalized(named[1]), (named[2] or named[3]).strip(), 'definition'
    if term := TERM.search(line):
        yield artifacts.normalized(term[2].strip(' .')), term[1].strip(), 'definition'
    left, _, tail = line.rpartition(',')
    if left and (intro := MARKER.match(tail.lstrip())):
        alias = tail.lstrip()[intro.end():].strip(' “”."')
        if (PARTY_ROLE.fullmatch(alias) or SHORT.fullmatch(alias) or
                re.fullmatch(r'(?:bên|đơn vị|nhà) [\w -]{1,50}', alias, re.I)):
            if not re.search(r'\b(?:và|hoặc|trong|sẽ|có|phải)\b|\d', alias, re.I):
                for anchor in endings(left):
                    yield anchor, alias, 'definition'
    for match in PARENS.finditer(line):
        raw = match[1].strip()
        alias = MARKER.sub('', raw).strip(' \t“”"\'')
        left = line[max(0, match.start() - 240):match.start()]
        right = line[match.end():match.end() + 256].lstrip()
        if raw == alias and CODE_CONTEXT.match(right):
            continue
        # Mixed-case roles are meaningful at an explicit party boundary, not in arbitrary parentheses.
        boundary = right.startswith((':', '–', '—', '- '))
        party_role = PARTY_ROLE.fullmatch(alias) and (boundary or ':' in left)
        if not (raw != alias or party_role or (alias.isupper() and SHORT.fullmatch(alias))):
            continue
        if boundary:
            # 'Bên giao thầu (CĐT): Công ty ...' names the party on the right.
            # A trailing contract qualifier is not part of the party name. Keep ordinary commas in names.
            party = PARTY_END.split(right[1:], maxsplit=1)[0]
            yield artifacts.normalized(party.strip(' .;')), alias, 'role'
        for anchor in endings(left):
            yield anchor, alias, 'definition'
    for match in EMAIL.finditer(line):
        left = line[max(0, match.start() - 240):match.start()].rstrip()
        if left.endswith('<'):
            label = re.split(r'[:,;>]', left[:-1])[-1].strip(' "')
            if 2 <= len(label.split()) <= 8:
                yield artifacts.normalized(match[0]), label, 'display-name'
            for anchor in endings(left[:-1]):
                yield anchor, match[0], 'contact'
        elif left.endswith(('—', '–', '-')):
            # Do not attach the final address on a list to an earlier recipient.
            for anchor in endings(left.rsplit(';', 1)[-1].split(',')[0]):
                yield anchor, match[0], 'contact'


def spelling_key(s: str) -> str:
    s = simplified(s)
    s = re.sub(r'\bco phan\b', 'cp', s)
    return re.sub(r'\btrach nhiem huu han\b', 'tnhh', s)


def one_typo(a: str, b: str) -> bool:
    """Conservative one-character comparison, never change digits or word boundaries."""
    if len(a) < len(b):
        a, b = b, a
    if len(b) < 12 or len(a) - len(b) > 1 or len(a.split()) != len(b.split()):
        return False
    if any(not (c.isalpha() or c == ' ') for c in a + b):
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(b))
    if len(a) == len(b):
        return a != b and a[i + 1:] == b[i + 1:]
    return a[i + 1:] == b[i:]


def evidence_lines(body: str):
    pos, previous = 0, None
    for raw in body.splitlines(keepends=True):
        start, pos = pos, pos + len(raw)
        line = unicodedata.normalize('NFC', raw.strip())
        # Wrap only a role header and one adjacent name, never cross a page, paragraph or field boundary.
        if previous and 0 < len(line) <= 240 and not any(c in line for c in ':()<>|'):
            offset, head, first = previous
            yield offset, head + ' ' + line, first + raw, True
        previous = (start, line, raw) if len(line) <= 240 and LAYOUT.search(line) else None
        if line:
            yield start, line, raw, False


def scan(index: sqlite3.Connection, names: dict):
    starts = defaultdict(set)
    initials = defaultdict(set)
    neighbors = defaultdict(set)
    for name in names:
        words = name.split()
        if 2 <= len(words) <= 12 and all(w.isalpha() for w in words):
            starts[simplified(words[0])].add(spelling_key(name))
            if len(words) >= 3:
                neighbors[(simplified(words[0]), len(words), len(spelling_key(name)))].add(name)
                initials[''.join(w[0] for w in words).upper()].add(name)
    by_key = defaultdict(set)
    for name in names:
        by_key[spelling_key(name)].add(name)
    for page, body in index.execute('SELECT page,text FROM pages ORDER BY page'):
        for start, line, raw, wrapped in evidence_lines(body):
            if line.startswith('>') or WITHHELD.search(line):
                continue
            # Bound the cost of pathological single-line sources. Long lines still support explicit definitions.
            hits = set(explicit(line))
            if not wrapped and len(line) <= 4096:
                tokens = list(TOKEN.finditer(line))
                for i, token in enumerate(tokens):
                    for name in initials.get(token[0], ()):
                        hits.add((name, token[0], 'initials'))
                    first = simplified(token[0])
                    possible = starts.get(first)
                    if possible:
                        for end in tokens[i + 1:i + 15]:
                            phrase = artifacts.normalized(line[token.start():end.end()])
                            key = spelling_key(phrase)
                            if token[0][0].isupper() and len(key) >= 12:
                                for size in (len(key) - 1, len(key), len(key) + 1):
                                    for name in neighbors.get((first, len(phrase.split()), size), ()):
                                        if one_typo(spelling_key(name), key):
                                            hits.add((name, line[token.start():end.end()], 'one-typo'))
                            if key in possible:
                                for name in by_key[key]:
                                    if name != phrase:
                                        hits.add((name, line[token.start():end.end()], 'spelling'))
            for anchor, alias, rule in sorted(hits):
                if (wrapped and rule != 'role') or alias.upper() in RESERVED:
                    continue
                if not (2 <= len(alias) <= 120 and alias.isprintable() and not alias.startswith('@')):
                    continue
                if not any(ch.isalpha() for ch in alias):
                    continue
                owners = names.get(anchor, ())
                if len(owners) != 1:
                    continue
                key, = owners
                if key in names.get(artifacts.normalized(alias), ()):
                    continue
                at = max(line.find(alias), 0)
                excerpt = line[max(0, at - 140):at + len(alias) + 140]
                yield key, alias, (page, start, rule, excerpt, hashlib.sha256(raw.encode()).hexdigest())


def latest(db: sqlite3.Connection, doc: str) -> sqlite3.Row:
    row = db.execute('SELECT * FROM documents JOIN current_docs USING(doc,revision) WHERE doc=?', (doc,)).fetchone()
    if not row:
        raise ValueError('Unknown document in this namespace')
    return row


def verify(digest: str, row: sqlite3.Row) -> None:
    if digest != row['sha256']:
        raise ValueError('Source changed: review the document revision before alias discovery or approval')


def discover(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    doc = latest(db, args.doc)
    names = defaultdict(set)
    for key, name in db.execute("SELECT id,folded FROM main.names WHERE namespace=scope() AND kind='entity'"):
        names[name].add(key)
    with artifacts.open_index(Path(doc['path'])) as (index, digest, _):
        verify(digest, doc)
        return enqueue(db, doc, scan(index, names))


def manual(db: sqlite3.Connection, args: argparse.Namespace, key: str) -> dict:
    doc = latest(db, args.doc)
    if (not args.alias.strip() or not args.alias.isprintable() or args.alias.strip().startswith('@')
            or not args.quote.strip() or not args.quote.isprintable() or not args.reason.strip()
            or not args.actor.strip()):
        raise ValueError('Provide a plain alias, exact single-line quotation, actor and reason')
    with artifacts.open_index(Path(doc['path'])) as (index, digest, _):
        verify(digest, doc)
        source = index.execute('SELECT text FROM pages WHERE page=?', (args.page,)).fetchone()
        if not source or args.quote not in source[0] or args.alias.strip() not in args.quote:
            raise ValueError('Expected the exact alias in a quote on the specified page')
        evidence = (args.page, source[0].index(args.quote), 'manual', args.quote,
                    hashlib.sha256(args.quote.encode()).hexdigest())
        return enqueue(db, doc, [(key, args.alias.strip(), evidence)], actor=args.actor, reason=args.reason)


def enqueue(db: sqlite3.Connection, doc: sqlite3.Row, candidates: Iterable,
            *, actor: str | None = None, reason: str | None = None) -> dict:
    added, mentions = 0, 0
    samples = []
    for key, alias, evidence in candidates:
        folded = artifacts.normalized(alias)
        if blocked(db, key, folded):
            continue
        cur = db.execute('INSERT INTO proposals(namespace,entity,alias,folded,doc,revision) '
                         'VALUES(scope(),?,?,?,?,?) ON CONFLICT DO NOTHING',
                         (key, alias, folded, doc['doc'], doc['revision']))
        if cur.rowcount:
            added += 1
            if len(samples) < 20:
                samples.append(dict(entity=key, alias=alias, page=evidence[0], rule=evidence[2]))
        cur = db.execute('INSERT OR IGNORE INTO mentions SELECT id,?,?,?,?,? FROM proposals '
                         'WHERE namespace=scope() AND entity=? AND folded=? AND doc=? AND revision=?',
                         (*evidence, key, folded, doc['doc'], doc['revision']))
        mentions += cur.rowcount
    details = dict(doc=doc['doc'], revision=doc['revision'], sha256=doc['sha256'], added=added, mentions=mentions)
    if added or mentions:
        if actor:
            event(db, 'propose', dict(details, entity=key, alias=alias, reason=reason), actor)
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
             FROM proposals p JOIN terms t ON t.kind='entity' AND t.id=p.entity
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
        item = dict(r)
        item['mention_count'] = db.execute('SELECT count(*) FROM mentions WHERE proposal=?', (r['id'],)).fetchone()[0]
        item['mentions'] = [dict(m) for m in db.execute('SELECT * FROM mentions WHERE proposal=? '
                                                        'ORDER BY page,start,rule LIMIT 5', (r['id'],))]
        rows.append(item)
    return rows


def review(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    p = db.execute('SELECT * FROM proposals WHERE namespace=scope() AND id=?', (args.id,)).fetchone()
    if not p or p['version'] != args.version:
        raise ValueError('Unknown proposal or stale version; read proposals again')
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
            if db.execute("SELECT 1 FROM names WHERE kind='entity' AND folded=?", (p['folded'],)).fetchone():
                raise ValueError('Alias belongs to another entity; resolve the collision explicitly')
    status = {'accept': 'accepted', 'reject': 'rejected', 'reopen': 'pending'}[args.action]
    db.execute('UPDATE proposals SET status=?,version=version+1 WHERE namespace=scope() AND id=?', (status, args.id))
    result = dict(proposal=args.id, version=args.version + 1, entity=p['entity'], alias=p['alias'],
                  doc=p['doc'], revision=p['revision'], previous=p['status'], status=status, reason=args.reason)
    event(db, 'review', result, args.actor)
    return result
