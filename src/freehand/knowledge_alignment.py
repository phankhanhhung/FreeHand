"""Compare source-bound measurement signatures, never infer entity identity or convert K facts."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from freehand import artifacts
from freehand.knowledge_store import event

# Additive v2 extension: old registries need no rewrite to read or to add signatures.
SCHEMA = '''
CREATE TABLE concept_signatures(
    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL, doc TEXT NOT NULL, revision INTEGER NOT NULL,
    concept TEXT NOT NULL, page INTEGER NOT NULL, quote TEXT NOT NULL, body TEXT NOT NULL,
    FOREIGN KEY(namespace,doc,revision) REFERENCES documents(namespace,doc,revision),
    UNIQUE(namespace,doc,revision,concept,page,quote)
);
CREATE TABLE concept_alignments(
    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL REFERENCES namespaces,
    lhs INTEGER NOT NULL REFERENCES concept_signatures, rhs INTEGER NOT NULL REFERENCES concept_signatures,
    assessment TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, CHECK(lhs<rhs), UNIQUE(namespace,lhs,rhs)
);
'''

ID = r'[^\W\d]\w*'
SCALE = {'fraction': 1, 'percent': 100, 'basis_points': 10000}
REQUIRED = ('measure', 'value_type', 'unit', 'period', 'scope', 'exclusions')


def encode(spec: Any) -> str:
    """Missing fields are unknown, not an empty set. IDs/units are case-sensitive, unlike document aliases."""
    if not isinstance(spec, dict) or not spec or spec.keys() - {*REQUIRED, 'formula'}:
        raise ValueError('Expected signature fields: ' + ', '.join(REQUIRED) + ', formula')
    data = {}
    for name, value in spec.items():
        if name in ('scope', 'exclusions'):
            if (not isinstance(value, list) or (name == 'scope' and not value)
                    or any(not isinstance(v, str) or not re.fullmatch(ID, v) for v in value)):
                raise ValueError(f'{name} must be a list of IDs; scope cannot be empty')
            data[name] = sorted(set(value))
        elif name == 'formula':
            if not isinstance(value, str) or not value.isprintable() or not value.strip() or len(value) > 500:
                raise ValueError('Expected a short single-line formula')
            data[name] = value.strip()
        elif not isinstance(value, str) or not re.fullmatch(ID, value):
            raise ValueError(f'Expected a controlled ID for {name}')
        else:
            data[name] = value
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


def installed(db: sqlite3.Connection) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='concept_signatures'").fetchone())


def save_signatures(db: sqlite3.Connection, doc: str, revision: int, records: list[tuple]) -> None:
    if not records:
        return
    if not installed(db):
        for stmt in SCHEMA.split(';'):
            if stmt.strip():
                db.execute(stmt)
    db.executemany('INSERT INTO concept_signatures VALUES(NULL,scope(),?,?,?,?,?,?)',
                   [(doc, revision, *row) for row in records])


@dataclass(frozen=True)
class Ratio:
    numerator: str
    denominator: str
    scale: int


def ratio(spec: dict) -> Ratio | None:
    # A deliberately small grammar. Unsupported formulas are data, never Python or K source.
    raw = spec.get('formula', '').replace('×', '*')
    m = re.fullmatch(rf'(?:(100|10000)\s*\*\s*)?({ID})\s*/\s*({ID})(?:\s*\*\s*(100|10000))?', raw)
    if not m or (m[1] and m[4]) or m[2] == m[3]:
        return None
    return Ratio(m[2], m[3], int(m[1] or m[4] or 1))


def compare(left: dict, right: dict) -> dict:
    a, b = left['signature'], right['signature']
    missing = [f'{side}.{field}' for side, spec in [('left', a), ('right', b)]
               for field in REQUIRED if field not in spec]
    different = [f for f in REQUIRED if f in a and f in b and a[f] != b[f]]
    if left['k_type'] != right['k_type']:
        different.append('k_type')
    result = dict(missing=missing, different=different, relation='undetermined')
    if missing:
        return result
    if any(k in different for k in ('measure', 'value_type', 'k_type', 'period')):
        return dict(result, relation='distinct')
    if 'exclusions' in different:
        return dict(result, reason='different exclusion rules')
    if 'formula' in a or 'formula' in b or a['unit'] in SCALE or b['unit'] in SCALE:
        x, y = ratio(a), ratio(b)
        if not x or not y or a['value_type'] != 'Real':
            return dict(result, reason='missing or unsupported rate formula or type')
        if SCALE.get(a['unit']) != x.scale or SCALE.get(b['unit']) != y.scale:
            return dict(result, reason='unknown rate unit or formula scale disagrees with unit')
        for field in ('numerator', 'denominator'):
            if getattr(x, field) != getattr(y, field):
                different.append(field)
        if 'numerator' in different or 'denominator' in different:
            return dict(result, relation='distinct')
        result['scales'] = [x.scale, y.scale]
    elif 'unit' in different:
        return dict(result, reason='no declared unit conversion')
    # Scope values are the complete set of atomic groups, not alternative tags for the same population.
    s, t = set(a['scope']), set(b['scope'])
    if s == t:
        relation = 'convertible' if 'unit' in different else 'equivalent'
    elif s > t:
        relation = 'broader'
    elif s < t:
        relation = 'narrower'
    else:
        relation = 'overlapping' if s & t else 'distinct'
    return dict(result, relation=relation)


def signatures(db: sqlite3.Connection, history: bool = False, *, ids: set[int] | None = None) -> list[dict]:
    if (ids is not None and not ids) or not installed(db):
        return []
    # A keyed review should not deserialize unrelated definitions or group every document revision.
    sql = """SELECT s.*,d.path,d.sha256,t.k_type,t.label,t.property,
             (SELECT max(c.revision) FROM documents c WHERE c.doc=s.doc) AS current_revision
             FROM concept_signatures s JOIN documents d USING(doc,revision)
             JOIN terms t ON t.kind='concept' AND t.id=s.concept WHERE s.namespace=scope()"""
    params = sorted(ids or ())
    if params:
        sql += ' AND s.id IN (' + ','.join('?' for _ in params) + ')'
    rows = []
    for r in db.execute(sql + ' ORDER BY s.id', params):
        if not history and r['revision'] != r['current_revision']:
            continue
        record = dict(r)
        record['signature'] = json.loads(record.pop('body'))
        rows.append(record)
    return rows


def check_source(row: dict) -> None:
    if row['revision'] != row['current_revision']:
        raise ValueError('Superseded signature: compare current revisions')
    with artifacts.open_index(Path(row['path'])) as (_, digest, _):
        if row['sha256'] != digest:
            raise ValueError('Source changed; refresh the document before review')


def assess(db: sqlite3.Connection, left: dict, right: dict) -> dict:
    result = compare(left, right)
    # Do not silently override a prior curated distinction or infer identity from a related-to edge.
    edges = db.execute('SELECT * FROM relations WHERE (source=? AND target=?) OR (source=? AND target=?)',
                       (left['concept'], right['concept'], right['concept'], left['concept']))
    for source, edge, _ in edges:
        if source == right['concept']:
            edge = {'broader': 'narrower', 'narrower': 'broader'}.get(edge, edge)
        if edge != 'related' and edge != result['relation']:
            return dict(result, relation='undetermined', reason='conflicting declared relation: ' + edge)
    return result


def align(db: sqlite3.Connection, left_id: int, right_id: int | None, save: bool) -> list[dict]:
    selected = {left_id, right_id} if right_id is not None else None
    current = {s['id']: s for s in signatures(db, ids=selected)}
    if left_id == right_id or left_id not in current or (right_id is not None and right_id not in current):
        raise ValueError('Expected different current signature IDs in this namespace')
    seed = current[left_id]
    rows = []
    for r in current.values():
        if right_id is not None and r['id'] != right_id:
            continue
        if r['id'] == left_id:
            continue
        if right_id is None and r['concept'] != seed['concept'] and not (
                seed['signature'].get('measure') and r['signature'].get('measure') == seed['signature']['measure']):
            continue
        left, right = sorted((seed, r), key=lambda item: item['id'])
        result = assess(db, left, right)
        record = dict(lhs=left['id'], rhs=right['id'], **result)
        ids = (left['id'], right['id'])
        created = False
        if save:
            cur = db.execute('INSERT INTO concept_alignments(namespace,lhs,rhs,assessment) '
                             'VALUES(scope(),?,?,?) ON CONFLICT DO NOTHING', (*ids, json.dumps(result)))
            created = bool(cur.rowcount)
        saved = db.execute('SELECT id,status,version,assessment FROM concept_alignments '
                           'WHERE namespace=scope() AND lhs=? AND rhs=?', ids).fetchone()
        if saved:
            record.update(id=saved['id'], status=saved['status'], version=saved['version'],
                          stale=json.loads(saved['assessment']) != result)
            if created:
                event(db, 'align', record)
        rows.append(record)
    return rows


def queue(db: sqlite3.Connection, history: bool = False, key: int | None = None, *, status: str | None = None,
          concept: str | None = None, offset: int = 0, limit: int | None = None) -> list[dict]:
    if limit == 0 or not installed(db):
        return []
    sql = 'SELECT * FROM concept_alignments WHERE namespace=scope()'
    params = []
    if key is not None:
        sql += ' AND id=?'
        params.append(key)
    if status:
        sql += ' AND status=?'
        params.append(status)
    cursor = db.execute(sql + ' ORDER BY id', params)
    rows = []
    # A relation can become stale even without a document revision. Page after all visibility checks.
    batch = min(128, limit or 128)
    while group := cursor.fetchmany(batch):
        ids = {r[side] for r in group for side in ('lhs', 'rhs')}
        by_id = {s['id']: s for s in signatures(db, history, ids=ids)}
        for r in group:
            if r['lhs'] not in by_id or r['rhs'] not in by_id:
                continue
            left, right = by_id[r['lhs']], by_id[r['rhs']]
            if concept and concept not in (left['concept'], right['concept']):
                continue
            record = dict(r)
            result = json.loads(record.pop('assessment'))
            stale = any(s['current_revision'] != s['revision'] for s in (left, right))
            stale = stale or result != assess(db, left, right)
            if status and not history and stale:
                continue
            if offset:
                offset -= 1
                continue
            rows.append(dict(record, left=left, right=right, stale=stale, **result))
            if len(rows) == limit:
                return rows
    return rows


def review(db: sqlite3.Connection, args: argparse.Namespace) -> dict:
    rows = queue(db, history=True, key=args.id)
    if not rows or rows[0]['version'] != args.version:
        raise ValueError('Missing alignment or stale decision version')
    row = rows[0]
    if not args.actor.strip() or not args.reason.strip():
        raise ValueError('Give the reviewer and reason')
    if (args.action == 'reopen') == (row['status'] == 'pending'):
        raise ValueError('Review pending proposals only; reopen an existing decision first')
    if args.action != 'reopen' and row['stale']:
        raise ValueError('Superseded alignment: compare the current definitions')
    if args.action == 'accept':
        if row['relation'] == 'undetermined':
            raise ValueError('Cannot accept an undetermined relation; supply the missing evidence')
        check_source(row['left'])
        check_source(row['right'])
    status = {'accept': 'accepted', 'reject': 'rejected', 'reopen': 'pending'}[args.action]
    db.execute('UPDATE concept_alignments SET status=?,version=version+1 WHERE namespace=scope() AND id=?',
               (status, args.id))
    result = dict(alignment=args.id, version=args.version + 1, previous=row['status'], status=status,
                  relation=row['relation'], reason=args.reason)
    event(db, 'review-alignment', result, args.actor)
    return result


def proof(db: sqlite3.Connection, key: int) -> str:
    rows = queue(db, key=key)
    if (not rows or rows[0]['stale'] or rows[0]['relation'] not in ('convertible', 'equivalent')
            or not rows[0].get('scales')):
        raise ValueError('Expected a current comparable rate pair')
    row = rows[0]
    if row['status'] == 'rejected':
        raise ValueError('Cannot generate a proof for a rejected alignment')
    check_source(row['left'])
    check_source(row['right'])
    a, b = row['scales']
    # Only fixed syntax and validated scale integers reach K, never a source expression or quote.
    return f'''module conversion
-- Alignment {key}: numeric identity only, assuming shared counts and a positive denominator.
concept Measure
  has count: Real fixed
  has eligible: Real fixed
  has source: Real fixed
  has target: Real fixed
law LeftRate
  for every x: Measure
  given x.eligible > 0
  states x.source = {a} * x.count / x.eligible
law RightRate
  for every x: Measure
  given x.eligible > 0
  states x.target = {b} * x.count / x.eligible
proposition SameRate
  for every x: Measure
  given x.eligible > 0
  states {a} * x.target = {b} * x.source
  derived from LeftRate, RightRate'''


def report(rows: list[dict], namespace: str) -> str:
    """Offline read-only review sheet. All external text is escaped; decisions stay behind the CLI."""
    def escape(value: Any) -> str:
        return html.escape(str(value))

    def cell(s: dict, field: str) -> str:
        if field == 'source':
            return f"{escape(s['doc'])} · v{s['revision']} · trang {s['page']}<br><small>{escape(s['sha256'])}</small>"
        if field in ('label', 'concept', 'quote', 'k_type'):
            return escape(s[field])
        v = s['signature'].get(field, '—')
        if isinstance(v, list):
            return escape(', '.join(v) or '∅')
        return escape(v)

    result = ['''<!doctype html><html lang="vi"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Đối chiếu khái niệm</title>
<style>body{margin:2rem auto;padding:0 1rem;max-width:68rem;font:16px/1.5 system-ui;color:#153342;background:#f3f7fa}
section{background:white;border:1px solid #cedae3;border-radius:12px;padding:1rem;margin:1rem 0;break-inside:avoid}
table{width:100%;border-collapse:collapse;table-layout:fixed}th,td{padding:.45rem;border-bottom:1px solid #dde6ec;
text-align:left;vertical-align:top;overflow-wrap:anywhere}th{width:20%}small{color:#526675}.flag{background:#fff0cf}
h2{margin:0;color:#145e62}code{overflow-wrap:anywhere}body{overflow-wrap:anywhere}</style>
<h1>Đối chiếu khái niệm</h1>''', f'<p>Phạm vi: {escape(namespace)} · {len(rows)} cặp · Bản chụp chỉ đọc.</p>',
              '<p>Quan hệ tính từ trái sang phải. Màu vàng: trường khác hoặc thiếu. Không tự gộp dữ kiện.</p>']
    for r in rows:
        a, b = r['left'], r['right']
        result.append(f"<section><h2>#{r['id']} · {escape(r['relation'])}</h2>")
        status = 'hết hiệu lực' if r['stale'] else r['status']
        result.append(f"<p>{escape(status)} · phiên bản quyết định {r['version']} · {escape(r.get('reason', ''))}</p>")
        if 'scales' in r and r['relation'] in ('convertible', 'equivalent'):
            x, y = r['scales']
            result.append(f'<p>Nếu cùng số đếm và mẫu số dương: phải = trái × {int(y)} / {int(x)}.</p>')
        result.append(f"<table><tr><th>Chữ ký</th><td>#{a['id']}</td><td>#{b['id']}</td></tr>")
        for f in ('label', 'concept', 'source', 'quote', 'k_type', *REQUIRED, 'formula'):
            if f == 'formula' and not any(f in s['signature'] for s in (a, b)):
                continue
            flag = f in r['different'] or any(m.endswith('.' + f) for m in r['missing'])
            flag = flag or (f == 'formula' and cell(a, f) != cell(b, f))
            cls = ' class="flag"' if flag else ''
            result.append(f'<tr{cls}><th>{f}</th><td>{cell(a, f)}</td><td>{cell(b, f)}</td></tr>')
        result.append('</table></section>')
    return '\n'.join(result) + '</html>'
