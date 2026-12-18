"""Registry workbench integration. Decisions only in disposable offline fixtures."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import http.client
import json
import threading
from urllib.parse import urlencode

import pytest

from freehand import cli, knowledge_workbench as wb, server
import test_web_e2e as e2e

chrome_page = e2e.chrome_page
ENTRIES = {}


@pytest.fixture
def case(tmp_path, capsys):
    path = tmp_path / 'reg.sqlite'

    def reg(*args, ns='case'):
        result = cli.main(['knowledge', '--db', str(path), '--namespace', ns, *map(str, args)])
        out, err = capsys.readouterr()
        assert result == 0, err
        return json.loads(out)

    terms = dict(module='policy', entities=[dict(id='p', label='Panel A', type='Trial')],
                 concepts=[dict(id='n', label='Count', type='Trial', property='count'),
                           dict(id='a', label='Rate A', type='Trial'), dict(id='b', label='Rate B', type='Trial')])
    sig = dict(measure='adoption', period='pilot', scope=['all'], unit='percent', value_type='Real', exclusions=[],
               formula='100 * done / total')
    docs = []
    for key, value, concept, signature in [('A', '40', 'a', sig), ('B', '50', 'b', dict(sig, unit='fraction',
                                                                                        formula='done / total'))]:
        quote = f'Panel A (Group A): {value}'
        label = f'Definition {key}: <example>'
        f = tmp_path / f'{key}.txt'
        f.write_text(quote + '\n' + label, encoding='utf-8')
        docs.append(dict(id=key, path=f.name, links=[dict(page=1, quote=quote, entity='@p', concept='@n', value=value),
                                                     dict(page=1, quote=label, concept='@'+concept,
                                                          signature=signature)]))
    m = tmp_path / 'manifest.json'
    m.write_text(json.dumps(dict(terms, documents=docs)), encoding='utf-8')
    reg('apply', m)
    reg('align', 1, 2, '--queue')
    reg('propose', '--actor', 'author', '--reason', 'candidate', '--alias', 'Group A', '--entity', '@p',
        '--doc', 'A', '--quote', 'Panel A (Group A)', '--page', 1)
    m.write_text(json.dumps(dict(module='policy', entities=[dict(id='other', label='Other namespace', type='Trial')])))
    reg('apply', m, ns='other')
    return path, reg


@contextlib.contextmanager
def serve(app):
    with wb.make_server(app) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            ENTRIES[httpd.server_port] = app.entry
            yield httpd.server_port
        finally:
            ENTRIES.pop(httpd.server_port)
            httpd.shutdown()
            thread.join(timeout=10)


def request(port, route, data=None, *, private=True, **headers):
    if private:
        route = '/' + ENTRIES[port] + route
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    if data is not None:
        headers = dict({'Content-Type': 'application/x-www-form-urlencoded', 'Origin': f'http://127.0.0.1:{port}'},
                       **headers)
    try:
        conn.request('GET' if data is None else 'POST', route, None if data is None else urlencode(data), headers)
        res = conn.getresponse()
        return res.status, res.read().decode(), res.headers
    finally:
        conn.close()


def form(app, **opts):
    return dict(dict(token=app.token, kind='alias', id='1', version='1', action='accept', reason='checked'), **opts)


def test_read_only_navigation_conflicts_and_source(case, tmp_path):
    path, reg = case
    before = path.read_bytes()
    app = wb.Workbench(path, 'case')
    with serve(app) as port:
        for route, match in [('/', 'Chỉ đọc'), ('/terms?q=Count', '@n'), ('/conflicts', '2 trích dẫn'),
                             ('/evidence?entity=p&concept=n', 'tr. 1'), ('/queue?kind=alias', 'Group A'),
                             ('/item?kind=alignment&id=1', 'convertible'), ('/proof?id=1', 'proposition SameRate'),
                             ('/item?kind=alias&id=1', 'Group A'), ('/documents', 'hiện hành'), ('/history', 'author')]:
            status, body, headers = request(port, route)
            assert status == 200 and match in body and 'no-store' in headers['Cache-Control']
            assert '<form method="post"' not in body and 'Other namespace' not in body
        args = dict(doc='A', revision=1, page=1, sha256=hashlib.sha256((tmp_path / 'A.txt').read_bytes()).hexdigest())
        url = '/source?' + urlencode(args)
        assert 'Definition A: &lt;example&gt;' in request(port, url)[1]
        assert request(port, '/review', form(app))[0] == 403
        (tmp_path / 'A.txt').write_text('new', encoding='utf-8')
        assert request(port, url)[0] == 400
    assert path.read_bytes() == before
    assert reg('proposals')['results'][0]['status'] == 'pending'


def test_versioned_form_one_decision_with_audit_and_reopen(case):
    path, reg = case
    app = wb.Workbench(path, 'case', 'test-reviewer')
    with serve(app) as port:
        status, _, headers = request(port, '/review', form(app))
        assert status == 303 and headers['Location'] == 'item?kind=alias&id=1'
        assert reg('entity', 'Group A')['results'][0]['id'] == 'p'
        assert request(port, '/review', form(app, action='reject'))[0] == 409
        assert request(port, '/review', form(app, version=2, action='reopen'))[0] == 303
        assert not reg('entity', 'Group A')['results']
        changes = reg('history')['results'][:2]
        assert [r['actor'] for r in changes] == ['test-reviewer'] * 2
        assert [r['details']['status'] for r in changes] == ['pending', 'accepted']
        assert request(port, '/review', form(app, version=3, action='reject'))[0] == 303
        assert 'Group A' in request(port, '/queue?kind=alias&history=1')[1]


def test_write_requires_own_form_origin_and_supported_action(case):
    path, reg = case
    app = wb.Workbench(path, 'case', 'test-reviewer')
    with serve(app) as port:
        assert request(port, '/terms', private=False)[0] == 404
        assert request(port, '/', Host='localhost')[0] == 403
        assert request(port, '/review', form(app, token=''), Origin='null')[0] == 403
        assert request(port, '/review', form(app, token=''))[0] == 403
        assert request(port, '/review', form(app, reason=''))[0] == 409
        assert request(port, '/review', form(app, action='publish'))[0] == 409
    assert reg('proposals')['results'][0]['version'] == 1


def test_hash_check_on_approval_and_namespace_boundary(case, tmp_path):
    path, reg = case
    with serve(wb.Workbench(path, 'other', 'local')) as port:
        assert request(port, '/item?id=1&kind=alias')[0] == 400
        assert request(port, '/item?id=1&kind=alignment')[0] == 400
        assert 'Other namespace' in request(port, '/terms')[1]
        assert 'Panel A' not in request(port, '/terms')[1]
    app = wb.Workbench(path, 'case', 'local')
    (tmp_path / 'A.txt').write_text('new', encoding='utf-8')
    with serve(app) as port:
        for kind in ('alignment', 'alias'):
            assert request(port, '/review', form(app, kind=kind))[0] == 409
    assert reg('alignments')['results'][0]['status'] == reg('proposals')['results'][0]['status'] == 'pending'


def test_impact_report_pinned_to_registry_and_version(case, tmp_path):
    path, _ = case
    digest = hashlib.sha256((tmp_path / 'A.txt').read_bytes()).hexdigest()
    before = dict(namespace='case', module='policy', doc='A', sha256=digest)
    report = dict(before=before, after=dict(before, sha256='0'*64), replayed=True, questions=[dict(
        question='p.count', status='changed', before=dict(used_facts={'g1': 'p.count'}), after=dict(
            used_facts={'g1': 'p.count'}))], changes={'facts': {'p.count': {'before': [dict(page=1, quote='40')],
                                                                         'after': [dict(page=1, quote='50')]}}})
    src = tmp_path / 'report.json'
    src.write_text(json.dumps(report))
    with serve(wb.Workbench(path, 'case', impact=src)) as port:
        status, text, _ = request(port, '/impact?q=p.count')
        assert status == 200 and digest in text and 'phiên bản chưa có trong kho' in text
        assert text.count('href="source?') == 1
    with pytest.raises(ValueError, match='does not match'):
        wb.Workbench(path, 'other', impact=src)


def test_chrome_alignment_review_and_audit(case, chrome_page):
    path, reg = case
    with serve(wb.Workbench(path, 'case', 'reviewer-browser')) as port:
        root = f'http://127.0.0.1:{port}/{ENTRIES[port]}'
        chrome_page.navigate(root + '/item?kind=alignment&id=1')
        assert chrome_page.eval("document.querySelectorAll('.pair article').length") == 2
        chrome_page.eval("document.querySelector('input[name=reason]').value='verified source comparison'; "
                         "document.querySelector('button[value=accept]').click()")
        chrome_page.wait_for("document.querySelector('button[value=reopen]') !== null")
        assert reg('alignments')['results'][0]['status'] == 'accepted'
        chrome_page.eval("document.querySelector('input[name=reason]').value='reread'; "
                         "document.querySelector('button[value=reopen]').click()")
        chrome_page.wait_for("document.querySelector('button[value=accept]') !== null")
        chrome_page.navigate(root + '/history')
        assert 'reviewer-browser' in chrome_page.eval('document.body.textContent')
        assert not chrome_page.exceptions


def test_launcher_has_copyable_fallback_for_sandboxed_preview():
    target = 'http://127.0.0.1:12345/example/'
    page = wb.launcher('a<b', 'test', target)
    assert 'a&lt;b' in page and f'>{target}</textarea>' in page
    assert 'target="_blank"' in page and f'href="{target}"' in page
    assert '<textarea readonly' in page and 'noopener noreferrer' in page


@pytest.mark.parametrize('kind,operation', [('alias', 'review'), ('alignment', 'review-alignment')])
def test_two_reviewers_race_for_one_version(case, kind, operation):
    path, reg = case
    alice, bob = (wb.Workbench(path, 'case', name) for name in ('alice', 'bob'))
    barrier = threading.Barrier(2)

    def submit(app, port, decision):
        barrier.wait(timeout=10)
        return request(port, '/review', form(app, kind=kind, action=decision))[0]

    with serve(alice) as first, serve(bob) as second, ThreadPoolExecutor(max_workers=2) as workers:
        a = workers.submit(submit, alice, first, 'accept')
        b = workers.submit(submit, bob, second, 'reject')
        assert sorted([a.result(), b.result()]) == [303, 409]
    changes = [r for r in reg('history')['results'] if r['operation'] == operation]
    assert len(changes) == 1
    winner, = changes
    assert winner['actor'] == ('alice' if a.result() == 303 else 'bob')
    assert winner['details']['status'] == ('accepted' if winner['actor'] == 'alice' else 'rejected')
    assert winner['details']['version'] == 2


@pytest.mark.parametrize('release,delay', [('6.6.87.2-microsoft-standard-WSL2', [1.5]), ('6.6.87-generic', [])])
def test_launcher_publication_waits_only_for_wsl_forwarding(case, tmp_path, monkeypatch, release, delay):
    path, _ = case
    launch = tmp_path / 'open.html'
    order = []

    def wait(seconds):
        assert not launch.exists()
        order.append(seconds)

    def serve_forever(server):
        assert launch.exists() and launch.stat().st_mode & 0o077 == 0
        assert f'127.0.0.1:{server.server_port}/' in launch.read_text(encoding='utf-8')
        order.append('serve')

    monkeypatch.setattr(wb.platform, 'release', lambda: release)
    monkeypatch.setattr(wb, 'sleep', wait)
    monkeypatch.setattr(wb.ThreadingHTTPServer, 'serve_forever', serve_forever)
    assert cli.main(['knowledge', '--db', str(path), '--namespace', 'case', 'workbench', '--launch-file',
                     str(launch)]) == 0
    assert order == [*delay, 'serve']


def test_browser_review_guards_and_relationships(case, tmp_path, chrome_page):
    path, reg = case
    text = ('Chủ đầu tư (CĐT): Panel A.\nChủ đầu tư (CĐT): Panel B.\n'
            'Bà Linh đại diện cho Panel A.\nPanel A (tên cũ: Old Panel).')
    (tmp_path / 'C.txt').write_text(text, encoding='utf-8')
    spec = dict(module='policy', entities=[dict(id='b', label='Panel B', type='Trial')],
                documents=[dict(id='C', path='C.txt', links=[])])
    manifest = tmp_path / 'terms.json'
    manifest.write_text(json.dumps(spec), encoding='utf-8')
    reg('apply', manifest)
    reg('discover', '--doc', 'C')
    left, right, old = reg('proposals', '--doc', 'C')['results']
    app = wb.Workbench(path, 'case', 'reviewer')
    with serve(app) as port:
        root = f'http://127.0.0.1:{port}/{ENTRIES[port]}'
        chrome_page.navigate(root + '/item?kind=alias&id=' + str(left['id']))
        assert 'competing_entity' in chrome_page.eval('document.body.textContent')
        assert not chrome_page.eval("document.querySelector('button[value=accept]') !== null")
        assert request(port, '/review', form(app, id=left['id']))[0] == 409
        assert request(port, '/review', form(app, id=right['id'], action='reject'))[0] == 303
        chrome_page.navigate(root + '/item?kind=alias&id=' + str(left['id']))
        assert 'Chỉ tra tên' in chrome_page.eval('document.body.textContent')
        chrome_page.eval("document.querySelector('input[name=reason]').value='fixture'; "
                         "document.querySelector('button[value=accept]').click()")
        chrome_page.wait_for("document.querySelector('button[value=reopen]') !== null")
        chrome_page.navigate(root + '/relationships?relation=represents')
        assert 'Linh → Panel A' in chrome_page.eval('document.body.textContent')
        chrome_page.eval("document.querySelector('td a').click()")
        chrome_page.wait_for("document.querySelector('pre')?.textContent.includes('Linh')")
        chrome_page.navigate(root + '/terms?' + urlencode({'q': 'CĐT'}))
        assert 'CĐT · C v1' in chrome_page.eval('document.body.textContent')
        chrome_page.navigate(root + '/item?kind=alias&id=' + str(old['id']))
        assert 'không dùng làm tên tra cứu' in chrome_page.eval('document.body.textContent')
        assert not chrome_page.exceptions


def test_relationships_escape_payloads_and_never_cross_namespaces(case, tmp_path):
    path, reg = case
    f = tmp_path / 'C.txt'
    f.write_text('Panel A (tên cũ: <img src=x>).', encoding='utf-8')
    manifest = tmp_path / 'terms.json'
    manifest.write_text(json.dumps(dict(module='policy', documents=[dict(id='C', path=f.name, links=[])])))
    reg('apply', manifest)
    reg('discover', '--doc', 'C')
    for ns in ('case', 'other'):
        with serve(wb.Workbench(path, ns)) as port:
            status, body, _ = request(port, '/relationships')
            assert status == 200 and '<img' not in body
            assert ('&lt;img src=x&gt;' in body) == (ns == 'case')


def test_long_source_opens_at_cited_line_not_at_beginning_of_conversation(case, tmp_path):
    from html import unescape
    import re
    db, reg = case
    source = tmp_path / 'long.txt'
    source.write_text('Beginning of thread\n' + 'Long message.\n'*1000 + 'Panel A (TST).', encoding='utf-8')
    manifest = tmp_path / 'long.json'
    manifest.write_text(json.dumps(dict(module='policy', documents=[dict(id='thread', path='long.txt', links=[])])))
    reg('apply', manifest)
    reg('discover', '--doc', 'thread')
    p, = reg('proposals', '--doc', 'thread')['results']
    with serve(wb.Workbench(db, 'case')) as port:
        for route in ('/relationships?doc=thread', '/item?kind=alias&id=' + str(p['id'])):
            status, body, _ = request(port, route)
            assert status == 200
            url = unescape(re.search(r'href="(source\?[^"]+)"', body)[1])
            status, text, _ = request(port, '/' + url)
            assert status == 200 and 'Panel A (TST)' in text and 'Beginning of thread' not in text
        source.write_text('a new document')
        assert request(port, '/' + url)[0] == 400


@contextlib.contextmanager
def serve_integrated(tmp_path, knowledge=None):
    with server.make_server(tmp_path, knowledge=knowledge)[0] as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd.server_port, httpd.RequestHandlerClass.hub
        finally:
            httpd.shutdown()
            thread.join(timeout=10)


def test_integrated_registry_ticket_is_read_only_and_scoped(case, tmp_path):
    path, _ = case
    before = path.read_bytes()
    with serve_integrated(tmp_path, wb.Workbench(path, 'case')) as (port, hub):
        auth = dict(Authorization='Bearer ' + hub.token)
        issue = '/api/ticket?' + urlencode(dict(scope=server.KNOWLEDGE_SCOPE))
        assert request(port, issue, private=False)[0] == 403
        status, body, _ = request(port, issue, private=False, **auth)
        assert status == 200
        ticket = json.loads(body)['ticket']
        root = f'{server.KNOWLEDGE_SCOPE}{ticket}/'
        status, body, headers = request(port, root + 'terms?q=Panel', private=False)
        assert status == 200 and '@p' in body and 'Other namespace' not in body
        assert headers['Cache-Control'] == 'no-store' and headers['Referrer-Policy'] == 'no-referrer'
        assert "frame-ancestors 'self'" in headers['Content-Security-Policy']
        assert request(port, root + 'terms?q=Panel&q=Other', private=False)[0] == 400
        assert request(port, root + 'terms', private=False, Host='example.test')[0] == 403
        assert request(port, root + 'unknown', private=False)[0] == 404
        assert request(port, '/api/state?ticket=' + ticket, private=False)[0] == 403
        assert request(port, root + 'review', {}, private=False, **auth)[0] == 403
        with hub.lock:
            hub.tickets.clear()
        assert request(port, root, private=False)[0] == 403
    assert path.read_bytes() == before


def test_web_rejects_invalid_knowledge_configuration(case, tmp_path, capsys):
    path, _ = case
    assert cli.main(['web', '--knowledge-db', str(path), '--knowledge-namespace', 'missing']) == 1
    assert 'Could not open Knowledge Workbench' in capsys.readouterr().err
    assert cli.main(['web', '--knowledge-db', str(tmp_path / 'missing.sqlite')]) == 1
    assert not (tmp_path / 'missing.sqlite').exists()
    assert cli.main(['web', '--knowledge-namespace', 'case']) == 1
    assert 'require --knowledge-db' in capsys.readouterr().err
    assert cli.main(['web', '--background', '--knowledge-db', str(path)]) == 1
    assert 'foreground' in capsys.readouterr().err


def test_chrome_integrated_knowledge_navigation_preserves_draft(case, tmp_path, chrome_page):
    path, _ = case
    page = chrome_page
    with serve_integrated(tmp_path, wb.Workbench(path, 'case')) as (port, hub):
        page.navigate(f'http://127.0.0.1:{port}/?token={hub.token}')
        page.wait_for("Boolean(document.querySelector('#knowledge-open svg'))")
        page.eval("$('input').value = 'Unsent draft'; $('knowledge-open').click()")
        frame = "$('knowledge-frame').contentDocument"
        page.wait_for(f"{frame}?.querySelector('main h1')?.textContent === 'Tổng quan'")
        page.wait_for(f"{frame}?.styleSheets.length === 1")
        page.eval(f"{frame}.querySelector('a[href=terms]').click()")
        page.wait_for(f"Boolean({frame}?.querySelector('input[name=q]'))")
        page.eval(f"{frame}.querySelector('input[name=q]').value = 'Panel'; {frame}.querySelector('button').click()")
        page.wait_for(f"{frame}?.URL.endsWith('?q=Panel') && {frame}.querySelector('tbody a')?.textContent === '@p'")
        page.eval(f"{frame}.querySelector('tbody a').click()")
        page.wait_for(f"Boolean({frame}?.querySelector('a[href^=source]'))")
        page.eval(f"{frame}.querySelector('a[href^=source]').click()")
        page.wait_for(f"{frame}?.querySelector('pre')?.textContent.includes('Panel A (Group A)')")
        page.eval("$('knowledge-close').click()")
        page.wait_for("!$('knowledge-dialog').open && $('knowledge-frame').hidden")
        assert page.eval("$('input').value") == 'Unsent draft'


def test_chrome_integrated_knowledge_without_registry_shows_setup(tmp_path, chrome_page):
    with serve_integrated(tmp_path) as (port, hub):
        chrome_page.navigate(f'http://127.0.0.1:{port}/?token={hub.token}')
        chrome_page.wait_for("Boolean(document.querySelector('#knowledge-open svg'))")
        chrome_page.eval("$('knowledge-open').click()")
        chrome_page.wait_for("$('knowledge-status').textContent.includes('--knowledge-db')")
        assert chrome_page.eval("$('knowledge-frame').hidden")
