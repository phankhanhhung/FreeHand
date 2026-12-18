"""Offline lifecycle checks, including a real v1 layout and unchanged kf form bytes."""
import hashlib
import json
import sqlite3

import pytest

from freehand import cli


@pytest.fixture
def reg(tmp_path, capsys):
    def run(*args, ns='default', db='registry.db', error=None, raw=False):
        command = ['knowledge', '--db', str(tmp_path / db), '--namespace', ns, *map(str, args)]
        code = cli.main(command)
        out, err = capsys.readouterr()
        if error:
            assert code == 1 and not out and error in err, (code, out, err)
            return
        assert code == 0 and not err, err
        return out if raw else json.loads(out)
    return run


def manifest(tmp_path, *, label='Công ty CP Vạn Thủy', module='contract', doc='contract', revision=0,
             body='Bên giao thầu (CĐT): Công ty CP Vạn Thủy', extra=()):
    path = tmp_path / f'{module}.{doc}.txt'
    path.write_text(body, encoding='utf-8')
    data = {'module': module, 'entities': [{'id': 'client', 'type': 'Org', 'label': label}, *extra],
            'concepts': [dict(id='name', type='Org', label='Name')],
            'documents': [{'id': doc, 'path': path.name, 'replaces': revision, 'links': [
                {'entity': '@client', 'concept': '@name', 'page': 1, 'quote': body.splitlines()[0],
                 'declaration': module + '/Rule'}]}]}
    f = tmp_path / 'manifest.json'
    f.write_text(json.dumps(data), encoding='utf-8')
    return f


def decide(reg, p, action, **kwargs):
    return reg('review', p['id'], action, '--version', p['version'], '--actor', 'tester', '--reason',
               'checked source page', **kwargs)


def test_namespaces_isolate_ids_proposals_queries_and_decisions(reg, tmp_path):
    reg('apply', manifest(tmp_path), ns='case1')
    reg('apply', manifest(tmp_path, label='Other firm', module='other', body='Other firm (CĐT)'), ns='case2')
    assert reg('namespaces')['results'] == [dict(namespace='case1', module='contract'),
                                           dict(namespace='case2', module='other')]
    reg('entity', error='Unknown namespace')
    for ns in ('case1', 'case2'):
        assert reg('discover', '--doc', 'contract', ns=ns)['added'] == 1
        assert len(reg('documents', ns=ns)['results']) == 1
        assert len(reg('find', ns=ns)['results']) == 1
    p, = reg('proposals', ns='case1')['results']
    assert p['alias'] == 'CĐT' and p['mentions'][0]['rule'] == 'role'
    decide(reg, p, 'accept', ns='case2', error='Unknown proposal')
    decide(reg, p, 'accept', ns='case1')
    assert reg('find', '--entity', 'CĐT', ns='case1')['results'][0]['declaration'] == 'contract/Rule'
    assert not reg('entity', 'CĐT', ns='case2')['results']
    assert len(reg('proposals', ns='case2')['results']) == 1
    assert len(reg('history', ns='case2')['results']) == 2
    reg('snapshot', '--output', tmp_path / 'copy.db')
    for ns in ('case1', 'case2'):
        assert reg('history', ns=ns) == reg('history', ns=ns, db='copy.db')
    reg('snapshot', '--output', tmp_path / 'copy.db', error='already exists')


def test_pending_no_effect_review_reopen_and_optimistic_version(reg, tmp_path):
    reg('apply', manifest(tmp_path))
    initial = reg('history')
    assert reg('discover', '--doc', 'contract', '--dry-run')['added'] == 1
    assert reg('history') == initial and not reg('proposals')['results']
    reg('discover', '--doc', 'contract')
    assert reg('discover', '--doc', 'contract')['mentions'] == 0
    p, = reg('proposals')['results']
    assert p['mentions'][0]['block_hash'] == p['sha256'] and not reg('entity', 'CĐT')['results']
    decide(reg, p, 'accept')
    decide(reg, p, 'reject', error='stale version')
    assert not reg('proposals')['results']
    accepted, = reg('proposals', '--history')['results']
    assert accepted['status'] == 'accepted' and reg('entity', 'CĐT')['results'][0]['id'] == 'client'
    decide(reg, accepted, 'reopen')
    assert not reg('entity', 'CĐT')['results']
    last = reg('history')['results'][0]
    assert last['actor'] == 'tester' and last['details']['previous'] == 'accepted'
    assert last['details']['status'] == 'pending' and last['details']['reason'] == 'checked source page'


def test_rejection_suppresses_across_documents_until_reopened(reg, tmp_path):
    for doc in ('contract', 'letter'):
        reg('apply', manifest(tmp_path, doc=doc))
        reg('discover', '--doc', doc)
    first = reg('proposals', '--limit', 1)
    second = reg('proposals', '--offset', first['next_offset'])['results'][0]
    decide(reg, first['results'][0], 'reject')
    assert reg('proposals')['results'] == []
    decide(reg, second, 'accept', error='already decided')
    reg('apply', manifest(tmp_path, doc='report'))
    assert reg('discover', '--doc', 'report')['added'] == 0
    decide(reg, reg('proposals', '--history')['results'][0], 'reopen')
    assert len(reg('proposals')['results']) == 2


def test_replacement_retires_alias_and_refuses_stale_approval(reg, tmp_path):
    reg('apply', manifest(tmp_path, body='Công ty CP Vạn Thủy (VTC)\nCông ty CP Vạn Thủy (CDT)'))
    reg('discover', '--doc', 'contract')
    a, b = reg('proposals')['results']
    decide(reg, a, 'accept')
    replacement = manifest(tmp_path, body='Updated', revision=1)
    reg('discover', '--doc', 'contract', error='Source changed')
    decide(reg, b, 'accept', error='Source changed')
    reg('apply', replacement)
    decide(reg, b, 'accept', error='superseded')
    assert not reg('proposals')['results'] and len(reg('proposals', '--history')['results']) == 2
    assert not reg('entity', a['alias'])['results']


def test_discovery_anchored_variants_and_collisions(reg, tmp_path):
    body = ('Công ty CP Vạn Thủy (sau đây gọi là “Nhà đầu tư”)\nCông ty Cổ phần Vạn Thủy\n'
            'Công ty CP Vạn Thủy (ACME)\nFrom: Trần Văn Hùng <hung@example.test>\n'
            'Tran Van Hung\nTVH\nReport (XXX)')
    other = [dict(id='hung', type='Person', label='Trần Văn Hùng'), dict(id='acme', type='Org', label='ACME')]
    reg('apply', manifest(tmp_path, body=body, extra=other))
    reg('discover', '--doc', 'contract')
    rows = {p['alias']: p for p in reg('proposals')['results']}
    assert set(rows) == {'Nhà đầu tư', 'ACME', 'hung@example.test', 'Tran Van Hung', 'TVH', 'Công ty Cổ phần Vạn Thủy'}
    assert rows['TVH']['entity'] == 'hung' and rows['Nhà đầu tư']['entity'] == 'client'
    decide(reg, rows['ACME'], 'accept', error='another entity')


def test_v1_preserves_old_file_and_k_forms(reg, tmp_path):
    old = tmp_path / 'old.sqlite'
    with sqlite3.connect(old) as db:
        db.executescript('''
        CREATE TABLE registry(module);
        INSERT INTO registry VALUES ('policy');
        CREATE TABLE terms(kind,id,label,k_type,property);
        INSERT INTO terms VALUES ('entity','p','Project','Pilot',NULL),('concept','n','Total','Pilot','count');
        CREATE TABLE names(kind,id,spelling,folded);
        INSERT INTO names VALUES ('entity','p','Project','project'),('concept','n','Total','total');
        CREATE TABLE relations(source,relation,target);
        CREATE TABLE documents(doc,revision,path,sha256,signature);
        INSERT INTO documents VALUES ('A',1,'old','123','a'),('A',2,'new','456','b');
        CREATE TABLE links(doc,revision,page,entity,concept,symbol,value,declaration,quote);
        INSERT INTO links VALUES ('A',1,1,'p','n',NULL,'30',NULL,'30'),('A',2,1,'p','n',NULL,'40',NULL,'40');
        CREATE VIEW current_docs AS SELECT doc,max(revision) AS revision FROM documents GROUP BY doc;
        ''')
    before = hashlib.sha256(old.read_bytes()).digest()
    old_form = reg('form', db=old, raw=True)
    reg('apply', manifest(tmp_path), db=old, error='migrate')
    reg('migrate', '--output', tmp_path / 'registry.db', ns='imported', db=old)
    assert reg('form', raw=True, ns='imported') == old_form
    assert reg('find', '--history', ns='imported') == reg('find', '--history', db=old)
    assert reg('history', ns='imported')['results'][0]['operation'] == 'migrate'
    assert before == hashlib.sha256(old.read_bytes()).digest()


def test_manual_alias_must_be_cited_and_is_not_a_decision(reg, tmp_path):
    line = 'Owner identifier: VN-3017.'
    reg('apply', manifest(tmp_path, body=line))
    cmd = ['propose', '--doc', 'contract', '--entity', '@client', '--alias', 'VN-3017',
           '--actor', 'author', '--reason', 'manual ID match', '--page', 1, '--quote']
    reg(*cmd, 'VN-3017 missing', error='exact alias')
    reg(*cmd, 'Owner', error='exact alias')
    reg(*cmd, line, '--dry-run')
    assert reg('proposals')['results'] == []
    assert reg(*cmd, line)['added'] == 1
    assert reg(*cmd, line)['added'] == 0
    p, = reg('proposals')['results']
    assert p['mentions'][0]['rule'] == 'manual' and not reg('entity', 'VN-3017')['results']
    assert reg('history')['results'][0]['actor'] == 'author'
    decide(reg, p, 'reject')
    spec = manifest(tmp_path, body=line)
    data = json.loads(spec.read_text())
    data['entities'][0]['aliases'] = ['VN-3017']
    spec.write_text(json.dumps(data))
    reg('apply', spec, error='do not bypass')


def test_alias_evidence_pagination_and_role_on_a_shared_line(reg, tmp_path):
    line = 'Chủ đầu tư (CĐT): Công ty CP Vạn Thủy. Nhà thầu: Khác.\n'
    reg('apply', manifest(tmp_path, body=line * 7))
    reg('discover', '--doc', 'contract')
    p, = reg('proposals')['results']
    assert p['alias'] == 'CĐT' and p['mention_count'] == 7 and len(p['mentions']) == 5
    batch = reg('mentions', p['id'], '--limit', 6)
    last, = reg('mentions', p['id'], '--offset', batch['next_offset'])['results']
    assert last['start'] == 6 * len(line) and last['sha256'] == p['sha256']
    reg('apply', manifest(tmp_path, module='other'), ns='elsewhere')
    assert reg('mentions', p['id'], ns='elsewhere')['results'] == []


def test_typo_matching_excludes_numbers_and_does_not_bind_candidates(reg, tmp_path):
    extra = [dict(id='case17', label='Hồ sơ hợp đồng 17', type='File')]
    reg('apply', manifest(tmp_path, body='Công ty CP Vạn Thủyy\nHồ sơ hợp đồng 18', extra=extra))
    reg('discover', '--doc', 'contract')
    p, = reg('proposals')['results']
    assert p['mentions'][0]['rule'] == 'one-typo' and p['entity'] == 'client'
    assert reg('entity', p['alias'])['results'] == []


@pytest.mark.parametrize('tail,expected', [(', theo hợp đồng tư vấn số 9.', True), (', chi nhánh miền Nam.', False),
                                           (', Công ty khác.', False), (', THEO HỢP ĐỒNG số 2.', True)])
def test_role_contract_qualifier_not_an_arbitrary_name_prefix(reg, tmp_path, tail, expected):
    body = 'Tư vấn giám sát (TVGS): Công ty CP Vạn Thủy' + tail
    reg('apply', manifest(tmp_path, body=body))
    reg('discover', '--doc', 'contract')
    found = {row['alias'] for row in reg('proposals')['results']}
    assert ('TVGS' in found) is expected
    assert not reg('entity', 'TVGS')['results']


@pytest.mark.parametrize('body,alias', [
    ('Bên cung ứng (Bên C): Công ty CP Vạn Thủy.', 'Bên C'),
    ('1.2. Nhà thầu: Công ty CP Vạn Thủy (Nhà thầu).', 'Nhà thầu'),
    ('Đơn vị: Công ty CP Vạn Thủy (gọi là Đơn vị xanh).', 'Đơn vị xanh'),
    ('Giám sát (GS): Công ty CP Vạn Thủy, do đơn vị khác thuê.', 'GS'),
    ('Công ty CP Vạn Thủy (Ban) đã ký hợp đồng.', None),
    ('Nhà thầu: Công ty CP Vạn Thủy (đã hết hạn).', None),
    ('Bên cung ứng (Bên B): Công ty CP Vạn Thủy, chi nhánh khác.', None),
])
def test_mixed_case_party_aliases_need_a_party_boundary_or_definition(reg, tmp_path, body, alias):
    reg('apply', manifest(tmp_path, body=body))
    reg('discover', '--doc', 'contract')
    rows = reg('proposals')['results']
    assert [r['alias'] for r in rows] == ([alias] if alias else [])
    if alias:
        assert not reg('entity', alias)['results']


@pytest.mark.parametrize('body,expected', [
    ('Chủ đầu tư (CĐT):\nCông ty CP Vạn Thủy.', 'CĐT'),
    ('Chủ đầu tư (Bên A) – Công ty CP Vạn Thủy.', 'Bên A'),
    ('Công ty CP Vạn Thủy, sau đây được gọi là Bên mua.', 'Bên mua'),
    ('Thuật ngữ “Chủ dự án” được dùng để chỉ Công ty CP Vạn Thủy.', 'Chủ dự án'),
    ('Công ty CP Vạn Thủy (USD) — doanh thu.', None),
    ('Công ty CP Vạn Thủy (ISO) có chứng chỉ.', None),
    ('Đính chính: Công ty CP Vạn Thủy (Bên A) là cách ghi sai, đã bị rút lại.', None),
    ('Không nên ghi “Công ty CP Vạn Thủy (VTC)” trong văn bản.', None),
    ('Không phải Chủ đầu tư (CĐT): Công ty CP Vạn Thủy.', None),
    ('Chủ đầu tư (CĐT):\n\nCông ty CP Vạn Thủy.', None),
    ('Chủ đầu tư (CĐT):\nCông ty CP Vạn Thủy, chi nhánh khác.', None),
    ('Chủ đầu tư (CĐT):\nBên A: Công ty CP Vạn Thủy.', None),
    ('Chủ đầu tư (CĐT):\nCông ty CP Vạn Thủy và các bên khác.', None),
    ('Công ty CP Vạn Thủy, sau đây gọi là Bên mua và các bên khác.', None),
    ('Công ty CP Vạn Thủy (CĐT) không còn là bên có quyền.', None),
])
def test_context_sensitive_definitions_are_only_proposals(reg, tmp_path, body, expected):
    reg('apply', manifest(tmp_path, body=body))
    reg('discover', '--doc', 'contract')
    proposals = reg('proposals')['results']
    assert [r['alias'] for r in proposals] == ([expected] if expected else [])
    if expected:
        assert not reg('entity', expected)['results']
        assert proposals[0]['status'] == 'pending'
        evidence, = proposals[0]['mentions']
        if '\n' in body:
            assert 'Công ty CP Vạn Thủy' in evidence['excerpt'] and evidence['start'] == 0
            assert evidence['block_hash'] == hashlib.sha256(body.encode()).hexdigest()


@pytest.mark.parametrize('body,expected', [
    ('Công ty CP Vạn Thủy được gọi tắt là VTC trong văn bản này.', 'VTC'),
    ('Công ty CP Vạn Thủy được gọi là “Nhà cung cấp” trong hợp đồng này.', 'Nhà cung cấp'),
    ('Trong hợp đồng này, “Bên mua” là Công ty CP Vạn Thủy.', 'Bên mua'),
    ('Đơn vị mua hàng (Bên mua): Công ty CP Vạn Thủy.', 'Bên mua'),
    ('Nhà sản xuất (Bên bán) — Công ty CP Vạn Thủy.', 'Bên bán'),
    ('Không gọi Công ty CP Vạn Thủy (VT) trong thông báo.', None),
    ('Công ty CP Vạn Thủy (XYZ) được đánh giá, trong ngoặc là mã hệ thống.', None),
    ('Công ty CP Vạn Thủy (HĐ) — số hợp đồng 156.', None),
    ('Trong hợp đồng này, “Bên mua” là Công ty CP Vạn Thủy và đối tác.', None),
    ('Công ty CP Vạn Thủy không được gọi tắt là VT trong hợp đồng này.', None),
    ('Công ty CP Vạn Thủy được gọi tắt là VTC hoặc TVC.', None),
    ('Công ty CP Vạn Thủy được gọi là bên làm việc nhanh.', None),
    ('Trong hợp đồng này, “Bên bán” không phải là Công ty CP Vạn Thủy.', None),
    ('Chi nhánh của Công ty CP Vạn Thủy được gọi tắt là CN trong hợp đồng này.', None),
    ('Trong văn bản này, “Bên mua” là Công ty CP Vạn Thủy (dự thảo).', None),
    ('Công ty CP Vạn Thủy (gọi tắt là XYZ) phụ trách hệ thống.', 'XYZ'),
])
def test_alias_cues_require_a_complete_declaration(reg, tmp_path, body, expected):
    reg('apply', manifest(tmp_path, body=body))
    reg('discover', '--doc', 'contract')
    results = reg('proposals')['results']
    assert [row['alias'] for row in results] == ([expected] if expected else [])
    assert all(row['status'] == 'pending' for row in results)
