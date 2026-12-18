"""Server-rendered registry pages. Markup is assembled only from escaped data and fixed controls."""
from __future__ import annotations

from argparse import Namespace
from html import escape
from pathlib import Path
import json
import re
from urllib.parse import urlencode

from freehand import artifacts, knowledge_aliases as aliases, knowledge_alignment as alignment
from freehand import knowledge_identity as identity

NAV = {'/': 'Tổng quan', '/documents': 'Tài liệu', '/terms': 'Thực thể & khái niệm', '/evidence': 'Bằng chứng',
       '/relationships': 'Quan hệ', '/conflicts': 'Giá trị khác nhau',
       '/queue': 'Hàng đợi duyệt', '/impact': 'Ảnh hưởng', '/history': 'Nhật ký'}
ROUTES = {*NAV, '/item', '/source', '/proof'}
LIMIT = 20


def h(value):
    return escape(str(value))


def number(value, minimum=1, maximum=2**31-1):
    if not re.fullmatch(r'[0-9]{1,10}', str(value)) or not minimum <= int(value) <= maximum:
        raise ValueError('Số không hợp lệ.')
    return int(value)


def url(path, **args):
    return (path.lstrip('/') or './') + ('?' + urlencode(args) if args else '')


def link(text, path, **args):
    return f'<a href="{h(url(path, **args))}">{h(text)}</a>'


def code(obj):
    return '<pre>' + h(json.dumps(obj, ensure_ascii=False, indent=2)) + '</pre>'


def layout(app, title, body):
    nav = ''.join(link(text, path) for path, text in NAV.items())
    mode = 'Chỉ đọc' if not app.actor else 'Duyệt với tên: ' + app.actor
    return (f'<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width, initial-scale=1"><title>{h(title)} · Knowledge Workbench</title>'
            f'<link rel="stylesheet" href="workbench.css"><header><b>Freehand · Knowledge Workbench</b>'
            f'<span>{h(mode)}</span></header><nav>{nav}</nav><main id="app"><small>{h(app.name)} / '
            f'{h(app.namespace)} / {h(app.module)}</small><h1>{h(title)}</h1>{body}</main></html>')


def table(labels, rows):
    headings = ''.join(f'<th scope="col">{h(v)}</th>' for v in labels)
    body = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in row) + '</tr>' for row in rows)
    if not body:
        return '<p class="empty">Không có bản ghi phù hợp.</p>'
    return f'<div class="scroll"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def paginate(path, args, result, cols, row):
    off = number(args.get('offset', 0), 0)
    nav = []
    for label, dest in [('← Trang trước', max(off - LIMIT, 0)), ('Trang sau →', off + LIMIT)]:
        if (dest < off) or (dest > off and len(result) > LIMIT):
            nav.append(link(label, path, **dict(args, offset=dest)))
    return table(cols, (row(r) for r in result[:LIMIT])) + '<p>' + ' · '.join(nav) + '</p>'


def source_link(r):
    # A whole mail archive may be a single physical page; include a little context before its evidence.
    focus = {'offset': r['start'] - 160} if 'start' in r.keys() and r['start'] > 160 else {}
    return link(f"{r['doc']} · v{r['revision']} · tr. {r['page']}", '/source', doc=r['doc'], revision=r['revision'],
                page=r['page'], sha256=r['sha256'], **focus)


def documents(db, args, off):
    sql = '''SELECT d.*,c.revision AS latest FROM documents d JOIN current_docs c USING(doc)
             ORDER BY d.doc,d.revision DESC LIMIT ? OFFSET ?'''
    rows = db.execute(sql, (LIMIT+1, off)).fetchall()
    return paginate('/documents', args, rows, ['Tài liệu', 'Bản', 'SHA-256', 'Truy nguồn'], lambda r: (
        h(r['doc']), h(r['revision']) + (' · hiện hành' if r['revision'] == r['latest'] else ' · lịch sử'),
        h(r['sha256']), source_link(dict(r, page=1)) + '<br>' + link('Trích dẫn', '/evidence', doc=r['doc'],
                                                                       revision=r['revision'])))


def terms(db, args, off):
    name = args.get('q', '').strip()
    sql = '''SELECT t.* FROM terms t WHERE instr(t.id,?) OR EXISTS
             (SELECT 1 FROM names n WHERE n.kind=t.kind AND n.id=t.id AND instr(n.folded,?))
             OR (t.kind='entity' AND EXISTS
             (SELECT 1 FROM local_names a WHERE a.id=t.id AND instr(a.folded,?)))
             ORDER BY t.kind,t.id LIMIT ? OFFSET ?'''
    q = artifacts.normalized(name)
    rows = db.execute(sql, (name.lstrip('@'), q, q, LIMIT+1, off)).fetchall()

    def row(r):
        names = db.execute('SELECT spelling FROM names WHERE kind=? AND id=? ORDER BY folded', (r['kind'], r['id']))
        labels = [h(n[0]) for n in names]
        if r['kind'] == 'entity':
            for a in db.execute('SELECT * FROM local_names WHERE id=? ORDER BY doc,folded', (r['id'],)):
                caption = f"{a['spelling']} · {a['doc']} v{a['revision']}"
                labels.append(link(caption, '/item', kind='alias', id=a['proposal']))
        return (h(r['kind']), link('@' + r['id'], '/evidence', **{r['kind']: r['id']}),
                '<br>'.join(labels), h(r['k_type']) + ('.' + h(r['property']) if r['property'] else ''))

    return (f'<form><label>Tên, bí danh hoặc ID <input name="q" value="{h(name)}"></label> <button>Tìm</button>'
            '</form>' + paginate('/terms', args, rows, ['Loại', 'ID / bằng chứng', 'Tên đã biết', 'K'], row))


def evidence(db, args, off):
    sql = 'SELECT l.*,d.sha256 FROM links l JOIN documents d USING(doc,revision) '
    params = []
    if 'revision' not in args:
        sql += 'JOIN current_docs USING(doc,revision) '
    else:
        if not args.get('doc'):
            raise ValueError('Chọn tài liệu cho phiên bản này.')
        number(args['revision'])
    sql += 'WHERE 1=1 '
    for key in ('doc', 'revision', 'entity', 'concept', 'declaration'):
        if key in args:
            sql += f'AND l.{key}=? '
            params.append(args[key])
    if args.get('laws') == '1':
        sql += 'AND l.declaration IS NOT NULL '
    rows = db.execute(sql + 'ORDER BY l.doc,l.revision,l.page,l.rowid LIMIT ? OFFSET ?',
                      (*params, LIMIT+1, off)).fetchall()
    return link('Chỉ liên kết luật K', '/evidence', laws=1) + paginate('/evidence', args, rows,
        ['Nguồn', 'Thực thể / khái niệm', 'Giá trị / khai báo', 'Trích dẫn'], lambda r: (
            source_link(r), h((r['entity'] or '—') + ' / ' + r['concept']),
            h(r['value'] or r['declaration'] or 'định nghĩa'), h(r['quote'])))


def conflicts(db, args, off):
    sql = '''SELECT entity,concept,count(DISTINCT value) AS n,count(*) AS citations FROM links
             JOIN current_docs USING(doc,revision) WHERE value IS NOT NULL GROUP BY entity,concept
             HAVING count(DISTINCT value)>1 ORDER BY entity,concept LIMIT ? OFFSET ?'''
    rows = db.execute(sql, (LIMIT+1, off)).fetchall()
    return ('<p>Cùng thực thể và khái niệm, khác chuỗi giá trị ở các bản hiện hành. Có thể khác kỳ hoặc đơn vị; '
            'đây không phải kết luận mâu thuẫn logic.</p>' + paginate('/conflicts', args, rows,
            ['Thực thể', 'Khái niệm', 'Số giá trị', 'Đối chiếu nguồn'], lambda r: (h(r['entity']), h(r['concept']),
             h(r['n']), link(f"{r['citations']} trích dẫn", '/evidence', entity=r['entity'], concept=r['concept']))))


def source(db, args, off):
    revision, page = number(args['revision']), number(args['page'])
    doc = args['doc']
    r = db.execute('SELECT sha256,path FROM documents WHERE doc=? AND revision=?', (doc, revision)).fetchone()
    if not r or args.get('sha256') != r[0]:
        raise ValueError('Không khớp tài liệu, phiên bản hoặc SHA-256.')
    # Re-open the registered source through Fastpath; never serve an arbitrary file or stale cached page as current.
    with artifacts.open_index(Path(r['path'])) as (idx, digest, _):
        if digest != r['sha256']:
            raise ValueError('Nguồn đã đổi SHA-256. Kiểm tra lại phiên bản trước khi dùng.')
        data = idx.execute('SELECT substr(text,?,12001) FROM pages WHERE page=?', (off + 1, page)).fetchone()
        if not data:
            raise ValueError('Không có trang vật lý này.')
    view = data[0][:12000]
    more = link('Đọc tiếp trang này', '/source', **dict(args, offset=off+len(view))) if len(data[0]) > 12000 else ''
    keys = ('doc', 'revision', 'sha256')
    choose = ''.join(f'<input type="hidden" name="{k}" value="{h(args[k])}">' for k in keys)
    return (f'<p>{h(doc)} · v{revision} · trang vật lý {page} · SHA-256 {h(r[0])}</p>'
            f'<form>{choose}<label>Đến trang <input name="page" type="number" min="1" value="{page}"></label> '
            f'<button>Mở</button></form><pre>{h(view) or "(Trang không có văn bản trích xuất.)"}</pre>{more}')


def relationships(db, args, off):
    fields = {'doc': 'Tài liệu', 'name': 'Tên', 'relation': 'Quan hệ', 'entity': 'Mã @id', 'message': 'Số thư'}
    query = {key: args.get(key, '') for key in fields}
    revision = number(args['revision']) if args.get('revision') else None
    rows = aliases.relationships(db, Namespace(**query, history=bool(revision), revision=revision, offset=off,
                                               limit=LIMIT))
    form = '<form>' + ' '.join(f'<label>{label} <input name="{key}" value="{h(query[key])}"></label>'
                              for key, label in fields.items()) + ' <button>Lọc bản hiện hành</button></form>'
    if revision:
        form += f'<p>Đang xem bản {revision}.</p>'

    def row(r):
        evidence = source_link(r) + ' · dòng ' + h(r['line'])
        if r['message']:
            evidence += ' · thư ' + h(r['message'])
        desc = h(r['subject'] or '—') + ' → ' + h(r['target'])
        status = h(r['status'])
        if r['proposal']:
            status = link(r['status'], '/item', kind='alias', id=r['proposal'])
        if r['stale']:
            status += ' · đã cũ'
        elif r['active_name']:
            status += ' · tên cục bộ đang dùng'
        for hint in r.get('role_hints', []):
            desc += '<br>Gợi ý: ' + link(f"@{hint['entity']} · dòng {hint['line']}", '/relationships',
                                        name=r['target'], doc=r['doc'], revision=r['revision'], relation='has_role')
        return (evidence, desc, h(r['relation']), status + '<br>' + h(', '.join(r['issues'])), h(r['excerpt']))

    return (form + '<p>Quan sát từ tài liệu, không tự xác nhận danh tính hay quyền đại diện.</p>'
            + paginate('/relationships', args, rows, ['Nguồn', 'Hai vế', 'Quan hệ', 'Trạng thái', 'Trích dẫn'], row))


def queue(db, args, off):
    kind = args.get('kind', 'alignment')
    history = args.get('history') == '1'
    if kind not in ('alignment', 'alias'):
        raise ValueError('Loại đề xuất không hợp lệ.')
    tabs = ' · '.join([link('Đối chiếu khái niệm', '/queue', kind='alignment'), link('Bí danh', '/queue', kind='alias'),
                       link('Gồm quyết định cũ' if not history else 'Chỉ chờ duyệt', '/queue', kind=kind,
                            history=int(not history))])
    if kind == 'alias':
        rows = aliases.proposals(db, Namespace(history=history, doc=None, offset=off, limit=LIMIT))
    else:
        rows = alignment.queue(db, history, status=None if history else 'pending', offset=off, limit=LIMIT+1)

    def row(r):
        desc = (r['alias'] + ' → ' + r['label'] if kind == 'alias'
                else r['left']['label'] + ' ↔ ' + r['right']['label'])
        stale = r.get('stale') or (kind == 'alias' and r['current_revision'] != r['revision'])
        return (link(f"#{r['id']} · {desc}", '/item', kind=kind, id=r['id']), h(r.get('relation', 'bí danh')),
                h(r['status']) + (' · lịch sử' if stale else ''), h(r['version']))

    return tabs + paginate('/queue', args, rows, ['Đề xuất', 'Quan hệ', 'Trạng thái', 'Phiên bản duyệt'], row)


def definition(r):
    return (f'<article><h3>{h(r["label"])}</h3><p>@{h(r["concept"])} · {h(r["k_type"])}</p>'
            f'{source_link(r)}<blockquote>{h(r["quote"])}</blockquote>{code(r["signature"])}</article>')


def item(db, app, args, off):
    key, kind = number(args['id']), args['kind']
    if kind == 'alignment':
        rows = alignment.queue(db, history=True, key=key)
        if not rows:
            raise ValueError('Không có cặp khái niệm trong namespace này.')
        r = rows[0]
        body = (f'<p>Quan hệ đề xuất: <b>{h(r["relation"])}</b></p><div class="pair">'
                + definition(r['left']) + definition(r['right']) + '</div>')
        body += '<h3>Căn cứ so sánh</h3>' + code({k: r[k] for k in ('reason', 'different', 'missing') if k in r})
        if r.get('scales') and not r['stale'] and r['status'] != 'rejected':
            body += link('Xem mệnh đề K cho phép đổi tỷ lệ', '/proof', id=key)
        stale, decidable = r['stale'], r['relation'] != 'undetermined'
    elif kind == 'alias':
        found = db.execute('SELECT p.*,t.label,c.revision AS current_revision FROM alias_state p '
                           "JOIN current_docs c USING(doc) JOIN terms t ON t.kind='entity' AND t.id=p.entity "
                           'WHERE p.id=?', (key,)).fetchone()
        if found is None:
            raise ValueError('Không có bí danh trong namespace này.')
        r = identity.describe(db, found)
        body = f'<h2>{h(r["alias"])} → {h(r["label"])} (@{h(r["entity"])})</h2>'
        effect = ('Chỉ tra tên trong đúng phiên bản này.' if r['binds_name']
                  else 'Chỉ ghi nhận quan hệ, không dùng làm tên tra cứu.')
        body += f'<p>{h(r["relation"])} · {h(r["doc"])} v{r["revision"]}. {effect}</p>'
        if r['issues']:
            body += '<p>Chưa thể dùng: ' + h(', '.join(r['issues'])) + '.</p>'
        body += link('Xem các quan hệ cùng tên', '/relationships', name=r['alias'], doc=r['doc'],
                     revision=r['revision'])
        body += ' · ' + link('Tra tên trong các tài liệu hiện hành', '/relationships', name=r['alias'])
        if r['relation'] in ('contact', 'display_name'):
            body += ' · ' + link('Đối chiếu các địa chỉ', '/relationships', entity='@' + r['entity'])
        hits = aliases.mentions(db, Namespace(id=key, offset=off, limit=LIMIT))
        body += paginate('/item', args, hits, ['Nguồn', 'Cách nhận diện', 'Đoạn gốc'], lambda m: (
            source_link(m), h(m['rule']), h(m['excerpt'])))
        stale, decidable = r['stale'], r['can_accept']
    else:
        raise ValueError('Loại đề xuất không hợp lệ.')
    body += f'<h2>Quyết định #{key}</h2><p>{h(r["status"])} · v{r["version"]}' + (' · đã cũ' if stale else '') + '</p>'
    body += '<p>Quyết định chỉ áp dụng cho ánh xạ này; không duyệt luật hoặc giá trị trong K.</p>'
    if app.actor and not stale:
        options = (['accept', 'reject'] if decidable else ['reject']) if r['status'] == 'pending' else ['reopen']
        labels = dict(accept='Chấp nhận', reject='Từ chối', reopen='Mở lại quyết định')
        inputs = dict(kind=kind, id=key, version=r['version'], token=app.token)
        hidden = ''.join(f'<input type="hidden" name="{k}" value="{h(v)}">' for k, v in inputs.items())
        buttons = ' '.join(f'<button name="action" value="{k}">{labels[k]}</button>' for k in options)
        body += (f'<form method="post" action="review">{hidden}<label>Lý do của {h(app.actor)} '
                 f'<input required name="reason" maxlength="500"></label> {buttons}</form>')
    return body


def impact_page(db, report, args):
    if not report:
        return '<p>Chưa gắn báo cáo. Chọn một JSON từ <code>freehand impact</code> bằng --impact-report khi mở web.</p>'
    body = '<p>Báo cáo đã lưu, không chạy lại K. ' + ('Đã chạy đối chiếu K.' if report['replayed'] else 'Chỉ dự báo.')
    body += '</p>' + table(['Câu hỏi', 'Kết quả', 'Tiền đề sử dụng'], (
        (link(q['question'], '/impact', q=q['question']), h(q['status']),
         'Khác nhau' if q.get('premise_set_changed') else '—') for q in report['questions']))
    target = args.get('q')
    if not target:
        return body
    q = next((q for q in report['questions'] if q['question'] == target), None)
    if not q:
        raise ValueError('Không có câu hỏi này.')
    body += f'<h2>{h(target)}</h2><div class="pair">'
    for side, label in [('before', 'Trước'), ('after', 'Sau')]:
        identity = report[side]
        body += f'<article><h3>{label}</h3><small>{h(identity["sha256"])}</small>'
        body += code(q.get(side) or q.get(side + '_candidate_path'))
        rec = db.execute('SELECT revision FROM documents WHERE doc=? AND sha256=? ORDER BY revision DESC LIMIT 1',
                         (identity['doc'], identity['sha256'])).fetchone()
        for prop in (q.get(side) or {}).get('used_facts', {}).values():
            for ref in report['changes']['facts'].get(prop, {}).get(side, []):
                caption = (source_link(dict(identity, revision=rec[0], page=ref['page'])) if rec else
                           h(f"{identity['doc']} · tr. {ref['page']} · phiên bản chưa có trong kho"))
                body += f'<p>{h(prop)} · {caption}</p><blockquote>{h(ref["quote"])}</blockquote>'
        body += '</article>'
    return body + '</div>'


def render(db, app, path, args):
    off = number(args.get('offset', 0), 0)
    title = NAV.get(path, {'/item': 'Hồ sơ đề xuất', '/source': 'Trang nguồn', '/proof': 'Mệnh đề K'}.get(path))
    if path == '/':
        counts = [('Tài liệu hiện hành', 'SELECT count(*) FROM current_docs', '/documents'),
                  ('Thực thể và khái niệm', 'SELECT count(*) FROM terms', '/terms'),
                  ('Liên kết hiện hành', 'SELECT count(*) FROM links JOIN current_docs USING(doc,revision)',
                   '/evidence')]
        body = '<div class="cards">' + ''.join('<article><strong>' + h(db.execute(sql).fetchone()[0]) + '</strong>'
                + link(label, route) + '</article>' for label, sql, route in counts) + '</div>'
        body += '<h2>Bắt đầu từ đâu?</h2><p>Đối chiếu nguồn trước khi quyết định. ' + link(
            'Mở hàng đợi duyệt', '/queue') + ' hoặc ' + link('tra một thực thể', '/terms') + '.</p>'
    elif path == '/item':
        body = item(db, app, args, off)
    elif path == '/impact':
        body = impact_page(db, app.impact, args)
    elif path == '/proof':
        body = '<p>Chỉ là mệnh đề số học được sinh ra, chưa chạy xác minh ở đây.</p><pre>' + h(
            alignment.proof(db, number(args['id']))) + '</pre>'
    elif path == '/history':
        rows = db.execute('SELECT * FROM events WHERE namespace=scope() ORDER BY id DESC LIMIT ? OFFSET ?',
                          (LIMIT+1, off)).fetchall()
        body = paginate(path, args, rows, ['Thời gian (UTC)', 'Người ghi', 'Tác vụ', 'Chi tiết'], lambda r: (
            h(r['created_at']), h(r['actor']), h(r['operation']), code(json.loads(r['details']))))
    else:
        body = {'/relationships': relationships, '/queue': queue,
                '/terms': terms, '/documents': documents, '/conflicts': conflicts,
                '/source': source, '/evidence': evidence}[path](db, args, off)
    return layout(app, title, body)
