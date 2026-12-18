"""Document-scoped identity resolution. All sources and decisions are disposable fixtures."""
import hashlib
import json
import sqlite3
import unicodedata

import pytest

from freehand import cli, knowledge_aliases, knowledge_store


FIRM = 'Công ty Minh Hà'
OTHER = 'Công ty Minh Sơn'
PERSON = 'Nguyễn Kim Ngân'


@pytest.fixture
def reg(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path / 'home'))

    def run(*args, ns='pilot', error=None, raw=False):
        rc = cli.main(['knowledge', '--db', str(tmp_path / 'db'), '--namespace', ns, *map(str, args)])
        out, err = capsys.readouterr()
        if error:
            assert rc == 1 and not out and error in err, (out, err)
        else:
            assert rc == 0 and not err, err
            return out if raw else json.loads(out)

    def setup(body, doc='A', *, extra=None, ns='pilot', links=(), replaces=0, error=None):
        source = tmp_path / (ns + doc + '.txt')
        source.write_bytes(body.encode('utf-8'))
        path = tmp_path / 'input.json'
        entities = dict(firm=FIRM, other=OTHER, person=PERSON, **(extra or {}))
        manifest = dict(module='trial', entities=[dict(id=k, label=v, type='Party') for k, v in entities.items()],
                        concepts=[dict(id='size', type='Party', label='Count', property='count')],
                        documents=[dict(id=doc, path=source.name, links=links, replaces=replaces)])
        path.write_text(json.dumps(manifest), encoding='utf-8')
        run('apply', path, ns=ns, error=error)
        return source

    run.setup = setup
    run.queue = lambda *args, **kw: run('proposals', *args, **kw)['results']
    run.edges = lambda *args, **kw: run('relationships', *args, **kw)['results']
    return run


def decide(reg, row, action='accept', **opts):
    return reg('review', row['id'], action, '--version', row['version'], '--actor', 'fixture',
               '--reason', 'tested in a fixture', **opts)


@pytest.mark.parametrize('text,expected', [
    ('{f} được hiểu là “Đơn vị nghiệm thu” trong phụ lục này.', 'Đơn vị nghiệm thu'),
    ('Bên đi thuê (Bên thuê): {f}.', 'Bên thuê'),
    ('Tại phụ lục này, {f} gọi tắt là MH.', 'MH'),
    ('Tại quy chế này, “Đơn vị chủ trì” được hiểu là {f}.', 'Đơn vị chủ trì'),
    ('{f}, sau đây gọi là “Đơn vị cung ứng”.', 'Đơn vị cung ứng'),
    ('{f} (sau đây viết tắt là “MHA”).', 'MHA'),
    ('{f} (hereinafter referred to as “Provider”).', 'Provider'),
    ('Theo thỏa thuận này, {f} có tên viết tắt là MHA.', 'MHA'),
    ('2.1. Nhà cung ứng (Bên bán) –\n{f}.', 'Bên bán'),
    ('{f} (KPI) nộp báo cáo chỉ tiêu KPI.', None),
    ('Chưa bao giờ gọi {f} (AB) như vậy.', None),
    ('Từ 2024 {f} (MHT) đã ngừng dùng tên viết tắt này.', None),
    ('{f} (HSE) — mã phòng ban.', None),
    ('{f} (HS03) - mã nội bộ.', None),
    ('{f} (12/12/2025).', None),
    ('{f} (CAD) — đồng tiền hạch toán.', None),
    ('{f} (Bên C) chỉ là ví dụ.', None),
    ('Người đại diện của {f} (ĐD) đã ký.', None),
    ('Ban điều hành {f} (BĐH).', None),
    ('Chi nhánh của {f}, sau đây gọi là Bên thuê.', None),
    ('Chủ đầu tư (CĐT): Công ty Minh Hải.', None),
    ('Chủ đầu tư (CĐT): Công ty Minh Hà Nam.', None),
    ('Chủ đầu tư (CĐT): Công ty Minh Hà, chi nhánh miền Bắc.', None),
    ('{f} (ĐH) — đây là mã dự án.', None),
    ('{f} (MHA) đã thôi sử dụng tên này.', None),
    ('{f} (MH) is no longer known by this name.', None),
    ('Có thể gọi {f} (MH) không?', None),
    ('Đề xuất: Bên thuê (BT): {f}.', None),
    ('DỰ THẢO\nNhà thầu (NT): {f}.', None),
    ('----- Original Message -----\n{f} (MHA).', None),
    ('Chủ đầu tư (CĐT):\n\n{f}.', None),
])
def test_complete_alias_queue_not_just_two_rules(reg, text, expected):
    reg.setup(text.format(f=FIRM))
    reg('discover', '--doc', 'A')
    rows = reg.queue()
    assert [(r['entity'], r['alias']) for r in rows] == ([('firm', expected)] if expected else [])
    assert all(r['status'] == 'pending' for r in rows)


def test_roles_in_two_documents_never_act_as_a_global_name(reg, tmp_path):
    for doc, name, subject, n in [('A', FIRM, 'firm', '20'), ('B', OTHER, 'other', '30')]:
        text = f'Chủ đầu tư (CĐT): {name}.\nCĐT: Count = {n}'
        link = dict(entity='@'+subject, concept='@size', value=n, quote='CĐT: Count = '+n, page=1)
        reg.setup(text, doc, links=[link])
        reg('discover', '--doc', doc)
    left, right = reg.queue()
    decide(reg, left)
    assert reg('entity', 'CĐT', '--doc', 'B')['results'] == []
    reg('find', '--entity', 'CĐT', '--doc', 'B', error='Unknown entity')
    assert [r['doc'] for r in reg('find', '--entity', 'CĐT')['results']] == ['A']
    decide(reg, right)
    assert all(r['relation'] == 'has_role' and r['scope'] == 'document' for r in (left, right))
    assert len(reg('entity', 'CĐT')['results']) == 2
    reg('find', '--entity', 'CĐT', error='Ambiguous entity')
    reg('form', '--entity', 'CĐT', error='Ambiguous entity')
    for doc, owner in [('A', 'firm'), ('B', 'other')]:
        row, = reg('entity', 'cđt', '--doc', doc)['results']
        assert row['id'] == owner and 'CĐT' not in row['names']
        assert row['local_names'][0]['doc'] == doc
        assert reg('find', '--entity', 'CĐT', '--doc', doc)['results'][0]['entity'] == owner
        assert 'let ' + owner + ':' in reg('form', '--entity', 'CĐT', '--doc', doc, raw=True)
        assert not any(r['name'] == 'CĐT' for r in reg('suggest', tmp_path / f'pilot{doc}.txt')['results'])
    reg('find', '--entity', 'CĐT', '--doc', 'A', '--history', error='@id')
    assert len(reg('find', '--entity', '@firm', '--history')['results']) == 1
    reg.setup('New source', 'A', replaces=1)
    assert reg('entity', 'CĐT', '--doc', 'A')['results'] == []
    assert reg('entity', 'CĐT')['results'][0]['id'] == 'other'
    assert reg.edges('--doc', 'A') == []
    assert reg.edges('--doc', 'A', '--history')[0]['stale']


def test_same_role_cannot_select_a_competing_holder_implicitly(reg):
    reg.setup(f'Bên cho thuê (Bên A): {FIRM}.\nBên cho thuê (Bên A): {OTHER}.')
    reg('discover', '--doc', 'A')
    left, right = reg.queue()
    assert all('competing_entity' in r['issues'] and not r['can_accept'] for r in (left, right))
    decide(reg, left, error='competing_entity')
    decide(reg, right, 'reject')
    decide(reg, left)
    assert reg('entity', 'Bên A')['results'][0]['id'] == 'firm'
    rejected = reg.queue('--history')[1]
    decide(reg, rejected, 'reopen')
    assert not reg('entity', 'Bên A')['results']


def test_historical_names_and_addresses_remain_edges_after_review(reg):
    reg.setup(f'{FIRM} (tên cũ: Hoa Sen).\nFrom: {PERSON} <ngan@example.test>')
    reg('discover', '--doc', 'A')
    rows = reg.queue()
    assert {r['relation'] for r in rows} == {'formerly_known_as', 'contact'}
    for row in rows:
        assert not row['binds_name'] and row['can_accept']
        decide(reg, row)
        assert reg('entity', row['alias'])['results'] == []
        assert reg('entity', row['alias'], '--doc', 'A')['results'] == []
    assert {r['status'] for r in reg.edges()} == {'accepted'}


@pytest.mark.parametrize('denial', [
    'Công ty Minh Hà không phải là Bên A.', 'Rút lại tên gọi Bên A.', 'Không còn sử dụng tên “Bên A”.',
    'Đính chính: Bên A là Công ty Minh Sơn.', 'Bên A không phải là Công ty Minh Hà.',
])
@pytest.mark.parametrize('reverse', [False, True])
def test_later_disavowal_is_source_evidence_in_either_order(reg, denial, reverse):
    name = f'Bên mua (Bên A): {FIRM}.'
    reg.setup('\n'.join([name, denial] if not reverse else [denial, name]))
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    assert not reg('entity', 'Bên A')['results']
    rows = reg.edges('--doc', 'A')
    assert {'different_from', 'supersedes', 'withdrawn'} & {r['relation'] for r in rows}
    assert any('disputed' in r['issues'] and r['subject'] == FIRM for r in rows)
    reg('propose', '--entity', '@firm', '--alias', 'Bên A', '--doc', 'A', '--page', 1, '--quote', name,
        '--actor', 'author', '--reason', 'not an override', error='disputed')


def test_distinct_relations_directions_and_sources(reg):
    text = '\n'.join([
        f'Bà {PERSON} đại diện cho {FIRM}.', f'Bà {PERSON} là nhân viên của {FIRM}.',
        f'{FIRM} ủy quyền cho bà {PERSON} ký hợp đồng.', f'Bà {PERSON} được {FIRM} ủy quyền.',
        f'{FIRM} không phải là {OTHER}.', f'{FIRM} (tên cũ: Hương Giang).',
        f'{FIRM} (viết tắt: MHA).', f'Bên bán (Bên A): {FIRM}.',
        f'Đính chính: Bên A là {OTHER}.',
        'Điều 1. Các bên, đại diện và thẩm quyền',
        'Ngày hoàn thành thực tế là ngày ghi trong Biên bản nghiệm thu có chữ ký của hai đại diện và TVGS trưởng.',
        'Chủ đầu tư thuê một giám sát khi đại diện khác đến.',
        'Nhà văn hóa Phú Thượng: loa thông báo lịch thi công.',
        f'Bà {PERSON} không đại diện {OTHER}.', f'Bà {PERSON} chưa được {OTHER} ủy quyền.',
        f'Nếu bà {PERSON} đại diện {OTHER} thì gửi bản sao.',
        f'Tổ chức đại diện (TCĐD) - {FIRM}.'])
    reg.setup(text)
    res = reg('discover', '--doc', 'A')
    hits = reg.edges()
    assert res['changed_relationships'] == len(hits) == 10, hits
    assert [r['relation'] for r in hits] == [
        'represents', 'employed_by', 'authorized_by', 'authorized_by', 'different_from', 'formerly_known_as',
        'same_as', 'has_role', 'supersedes', 'has_role']
    assert all(r['doc'] == 'A' and r['revision'] == r['page'] == 1 for r in hits)
    assert all(r['excerpt'] == text.splitlines()[r['line']-1] for r in hits)
    assert all(r['sha256'] == hashlib.sha256(text.encode()).hexdigest() for r in hits)
    assert reg.edges('--entity', '@person') == hits[:4]
    assert reg.edges('--relation', 'has_role') == [hits[7], hits[9]]
    assert reg.edges('--name', 'bên A') == hits[7:9]
    for row in hits[:4]:
        assert row['entity'] == 'person' and row['targets'] == ['firm'] and row['status'] == 'observed'
    assert hits[8]['subject'] == OTHER and hits[8]['target'] == 'Bên A'
    assert {p['alias'] for p in reg.queue()} == {'Hương Giang', 'MHA', 'TCĐD'}
    assert {r['id'] for r in reg('entity', PERSON)['results']} == {'person'}


def test_duplicate_primary_names_do_not_identify_a_party(reg):
    reg.setup(f'Chủ đầu tư (CĐT): {FIRM}.', extra={'twin': FIRM})
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    hit, = reg.edges('--name', 'CĐT')
    assert hit['entity'] is None and hit['owners'] == ['firm', 'twin']
    assert hit['issues'] == ['ambiguous_subject']
    reg('propose', '--doc', 'A', '--entity', '@firm', '--alias', 'CĐT', '--quote', 'Chủ đầu tư (CĐT)',
        '--page', 1, '--actor', 'author', '--reason', 'guess', error='ambiguous_subject')


def test_new_manifest_homonym_suspends_active_name(reg, tmp_path):
    reg.setup(f'Chủ đầu tư (CĐT): {FIRM}.')
    reg('discover', '--doc', 'A')
    decide(reg, reg.queue()[0])
    manifest = tmp_path / 'extra.json'
    manifest.write_text(json.dumps(dict(module='trial', entities=[dict(id='twin', label=FIRM, type='Party')])))
    reg('apply', manifest)
    assert reg('entity', 'CĐT')['results'] == []
    row, = reg.queue('--history')
    assert row['status'] == 'accepted' and row['issues'] == ['ambiguous_subject']


def test_unregistered_holder_blocks_acceptance_and_manual_cannot_bypass(reg):
    text = f'Bên mua (Bên A): {FIRM}.\nBên mua (Bên A): Công ty phía Nam.'
    reg.setup(text)
    reg('discover', '--doc', 'A')
    candidate, = reg.queue()
    assert 'unknown_competitor' in candidate['issues']
    decide(reg, candidate, error='unknown_competitor')
    reg('propose', '--doc', 'A', '--entity', '@other', '--alias', 'Bên A', '--quote', text.splitlines()[0],
        '--page', 1, '--actor', 'author', '--reason', 'guess', error='another entity')


@pytest.mark.parametrize('second,issue', [(f'{PERSON} <ngan2@demo.test>', 'multiple_mailboxes'),
                                          ('Bùi Nhật Thanh <ngan@demo.test>', 'shared_mailbox')])
def test_mailbox_collisions_include_unregistered_people_and_later_pages(reg, second, issue):
    first = f'From: {PERSON} <ngan@demo.test>'
    reg.setup(f'=== Message 1 ===\n{first}\n\n=== Message 2 ===\nFrom: {second}')
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    edges = reg.edges('--relation', 'contact')
    assert [r['message'] for r in edges] == ['1', '2']
    assert all(issue in e['issues'] for e in edges)
    reg('propose', '--doc', 'A', '--entity', '@person', '--alias', 'ngan@demo.test', '--quote', first,
        '--page', 1, '--actor', 'author', '--reason', 'guess', error=issue)


def test_contact_reverse_and_plain_alias_are_not_identity_transitive(reg):
    reg.setup(f'From: {PERSON} <ngan@demo.test>\n{FIRM} (MMH).\nMMH (M2A).',
              extra={'address': 'ngan@demo.test'})
    reg('discover', '--doc', 'A')
    rows = reg.queue()
    assert {p['relation'] for p in rows} == {'same_as', 'display_name', 'contact'}
    for p in rows:
        decide(reg, p)
    assert reg('entity', 'ngan@demo.test')['results'][0]['id'] == 'address'
    assert reg('entity', PERSON)['results'][0]['id'] == 'person'
    assert reg('discover', '--doc', 'A')['added'] == 0
    assert not reg('entity', 'M2A')['results']


def test_multiple_manual_submissions_survive_discovery_but_do_not_upgrade_contacts(reg):
    lines = [f'{FIRM} has number REF123.', f'{OTHER} has number REF456.', f'From: {PERSON} <n@example.test>']
    reg.setup('\n'.join(lines))
    for n, (key, alias) in enumerate([('firm', 'REF123'), ('other', 'REF456'), ('person', 'n@example.test')]):
        reg('propose', '--doc', 'A', '--entity', '@'+key, '--alias', alias, '--quote', lines[n],
            '--page', 1, '--actor', 'author', '--reason', 'case')
    reg('discover', '--doc', 'A')
    for row in reg.queue():
        assert row['can_accept']
        decide(reg, row)
    confirmed = reg.queue('--history')
    history = reg('history')
    again = reg('discover', '--doc', 'A')
    assert again['mentions'] == again['changed_profiles'] == again['changed_relationships'] == 0
    assert history == reg('history') and confirmed == reg.queue('--history')
    assert reg('entity', 'REF123')['results'][0]['id'] == 'firm'
    assert reg('entity', 'REF456')['results'][0]['id'] == 'other'
    assert not reg('entity', 'n@example.test')['results']


def test_wrapped_declaration_dry_run_namespace_and_snapshot(reg, tmp_path):
    text = unicodedata.normalize('NFD', 'Chủ đầu tư (CĐT):\r\n' + FIRM + '.')
    for ns in ('pilot', 'different'):
        reg.setup(text, ns=ns)
    db = tmp_path / 'db'
    before = db.read_bytes()
    assert reg('discover', '--doc', 'A', '--dry-run')['changed_relationships'] == 1
    assert not reg.edges() and before == db.read_bytes()
    reg('discover', '--doc', 'A')
    assert reg.edges(ns='different') == []
    e, = reg.edges('--entity', '@firm')
    assert (e['line'], e['start'], e['block_hash']) == (1, 0, hashlib.sha256(text.encode()).hexdigest())
    decide(reg, reg.queue()[0])
    snap = tmp_path / 'copy'
    reg('snapshot', '--output', snap)
    with sqlite3.connect(snap) as copy:
        knowledge_store.bind(copy, 'pilot')
        assert copy.execute('select spelling, doc from local_names').fetchall() == [('CĐT', 'A')]
        assert copy.execute('pragma foreign_key_check').fetchall() == []
    assert not reg('entity', 'CĐT', ns='different')['results']


def test_retraction_affects_other_pages_but_not_other_sources():
    with sqlite3.connect(':memory:') as idx:
        idx.execute('CREATE TABLE pages(page,text)')
        idx.execute('INSERT INTO pages VALUES(1,?)', (f'Bên bán (Bên A): {FIRM}.',))
        names = {'công ty minh hà': {'firm'}}
        assert len(list(knowledge_aliases.scan(idx, names))) == 1
        idx.execute('INSERT INTO pages VALUES(2,?)', ('Rút lại tên gọi Bên A.',))
        assert not list(knowledge_aliases.scan(idx, names))


def test_v2_unclassified_accepted_name_needs_explicit_recheck_no_migration_on_read(reg, tmp_path):
    line = f'Bên bán (Bên A): {FIRM}.'
    reg.setup(line)
    db = tmp_path / 'db'
    with sqlite3.connect(db) as copy:
        copy.execute('INSERT INTO proposals(namespace,entity,alias,folded,doc,revision,status,version) '
                     'VALUES(?,?,?,?,?,?,?,?)', ('pilot', 'firm', 'Bên A', 'bên a', 'A', 1, 'accepted', 2))
        copy.execute('INSERT INTO mentions VALUES(1,1,0,?,?,?)',
                     ('role', line, hashlib.sha256(line.encode()).hexdigest()))
    before = db.read_bytes()
    assert not reg('entity', 'Bên A')['results'] and not reg.edges()
    existing, = reg.queue('--history')
    assert existing['issues'] == ['needs_rescan'] and before == db.read_bytes()
    reg('discover', '--doc', 'A')
    assert not reg('entity', 'Bên A')['results']
    decide(reg, existing, 'reopen')
    pending, = reg.queue()
    decide(reg, pending, error='needs_rescan')
    reg('discover', '--doc', 'A')
    decide(reg, pending, error='stale version')
    decide(reg, reg.queue()[0])
    assert reg('entity', 'Bên A', '--doc', 'A')['results'][0]['id'] == 'firm'


def test_two_sources_local_name_does_not_import_links_or_symbols(reg):
    reg.setup(f'{FIRM} (MHA).')
    reg('discover', '--doc', 'A')
    decide(reg, reg.queue()[0])
    link = dict(entity='MHA', concept='@size', value='42', page=1, quote='MHA: Count = 42')
    reg.setup('MHA: Count = 42', 'B', links=[link], error='Unknown entity')
    link.update(entity='@firm')
    reg.setup('MHA: Count = 42', 'B', links=[link])
    assert reg('find', '--entity', 'MHA')['results'] == []
    assert reg('find', '--entity', '@firm')['results'][0]['doc'] == 'B'
    reg('form', '--entity', 'MHA', error='No matching facts')


def test_manifest_spelling_does_not_win_over_local_conflict(reg):
    reg.setup(f'Chủ đầu tư (CĐT): {FIRM}.\nCĐT: Count = 50', extra={'catalog': 'CĐT'})
    reg('discover', '--doc', 'A')
    pending, = reg.queue()
    assert pending['issues'] == ['name_collision']
    reg('find', '--doc', 'A', '--entity', 'CĐT', error='Ambiguous entity')
    reg('find', '--entity', 'CĐT', error='Ambiguous entity')
    assert not reg('find', '--doc', 'A', '--entity', '@catalog')['results']
    reg.setup('Another party.', 'B')
    assert not reg('find', '--doc', 'B', '--entity', 'CĐT')['results']
    decide(reg, pending, 'reject')
    assert not reg('find', '--doc', 'A', '--entity', 'CĐT')['results']


def test_adding_another_entity_cannot_steal_an_accepted_spelling(reg, tmp_path):
    reg.setup(f'Chủ đầu tư (CĐT): {FIRM}.')
    reg('discover', '--doc', 'A')
    decide(reg, reg.queue()[0])
    path = tmp_path / 'another.json'
    path.write_text(json.dumps(dict(module='trial', entities=[dict(id='intruder', type='Party', label='CĐT')])))
    reg('apply', path, error='do not bypass')
    assert reg('entity', 'CĐT', '--doc', 'A')['results'][0]['id'] == 'firm'


def test_legacy_registry_is_copy_upgraded_not_reinterpreted(reg, tmp_path):
    reg.setup(f'Chủ đầu tư (CĐT): {FIRM}.')
    reg.setup('Other namespace.', ns='elsewhere')
    path = tmp_path / 'db'
    with sqlite3.connect(path) as db:
        db.executescript('''DROP TABLE IF EXISTS alias_profiles; DROP TABLE IF EXISTS entity_evidence;
                          DROP INDEX IF EXISTS alias_competitors; DROP INDEX IF EXISTS alias_spelling;
                          PRAGMA user_version=2;''')
        db.execute('INSERT INTO proposals(namespace,entity,alias,folded,doc,revision,status,version) '
                   'VALUES(?,?,?,?,?,?,?,?)', ('pilot', 'firm', 'CĐT', 'cđt', 'A', 1, 'accepted', 2))
    before = path.read_bytes()
    assert not reg('entity', 'CĐT')['results'] and reg.queue('--history')[0]['issues'] == ['needs_rescan']
    reg('discover', '--doc', 'A', error='migrate --output')
    reg('review', 1, 'reopen', '--version', 2, '--actor', 'x', '--reason', 'y', error='migrate --output')
    assert reg('snapshot', '--output', tmp_path / 'backup')['schema'] == 2
    new = tmp_path / 'upgraded'
    assert reg('migrate', '--output', new)['schema'] == 3
    assert before == path.read_bytes()
    with sqlite3.connect(new) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0] == 3
        assert db.execute('SELECT count(*) FROM namespaces').fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM events WHERE operation="migrate"').fetchone()[0] == 2
        assert db.execute('pragma foreign_key_check').fetchall() == []
    path.rename(tmp_path / 'legacy')
    new.rename(path)
    assert not reg('entity', 'CĐT')['results']
    decide(reg, reg.queue('--history')[0], 'reopen')
    reg('discover', '--doc', 'A')
    decide(reg, reg.queue()[0])
    assert reg('entity', 'CĐT')['results'][0]['id'] == 'firm'


@pytest.mark.parametrize('source,targets', [
    ('Công ty Minh Hạ', []), ('Công ty Minh Hã', []), ('Công ty Mỹ Hà', []),
    ('Cong ty Minh Ha', [('firm', 'Cong ty Minh Ha')]),
    ('Công ty Minh Hà (tên thường gọi là “Sao Mới”).', [('firm', 'Sao Mới')]),
    ('Trong phạm vi hợp đồng này, Công ty Minh Hà được gọi là “Bên cung cấp”.', [('firm', 'Bên cung cấp')]),
    ('Chủ đầu tư (CĐT): Công ty Minh Hà. Đơn vị tư vấn (ĐVTV): Công ty Minh Sơn.',
     [('firm', 'CĐT'), ('other', 'ĐVTV')]),
    ('Công ty Minh Hà (MH); Công ty Minh Sơn (MS).', [('firm', 'MH'), ('other', 'MS')]),
    ('Nhà thầu (NT): Công ty Minh Hà. Ông Bình không phải là đại diện.', [('firm', 'NT')]),
    ('Nhà thầu (NT): Công ty Minh Hà. Đính chính: NT là Công ty Minh Sơn.', []),
    ('Công ty Minh Hà (MH).\nĐính chính: viết “MS” thay cho “MH”.', []),
    ('Công ty Minh Hà (MH).\nHủy cách gọi MH kể từ hôm nay.', []),
    ('Công ty Minh Hà (MH).\nCông ty Minh Hà không được gọi tắt là MH.', []),
    ('Công ty Minh Hà (MH).\nCách gọi “MH” đã bị thu hồi.', []),
    ('Công ty Minh Hà (MHA).\nKhông sử dụng tên gọi MHA nữa.', []),
    ('Công ty Minh Hà (MH).\nCông ty Minh Sơn không phải là MH.', [('firm', 'MH')]),
    ('Đại diện: Công ty Minh Hà (DD).', []),
    ('Mẫu đơn (BA): Công ty Minh Hà.', []),
    ('Công ty Minh Hà (MH) là ký hiệu của số hiệu bản vẽ.', []),
    ('Công ty Minh Hà (MH), tên gọi này đã hết hiệu lực.', []),
    ('Công ty Minh Hà (MHH) đã ngừng sử dụng tên giao dịch này.', []),
    ('Công ty Minh Hà (MHA) was never called that.', []),
    ('Công ty Minh Hà (AMP) — mã sản phẩm.', []),
    ('Công ty Minh Hà (HA) – viết tắt của hạng mục công trình.', []),
    ('Công ty Minh Hà (viết tắt là HS2).', [('firm', 'HS2')]),
    ('Công ty Minh Hà có tên viết tắt là “MH” hoặc “MHA”.', []),
    ('Công ty Minh Hà (MH) or Công ty Minh Sơn (MH).', []),
    ('Công ty Minh Hà (tên cũ là “Vầng Trăng”).', [('firm', 'Vầng Trăng')]),
    ('Công ty Minh Hà, hereinafter referred to as “Supplier”.', [('firm', 'Supplier')]),
    ('Công ty Minh Hà (MH) là cách gọi chưa được duyệt.', []),
    ('Nguyễn Kim Ngân <ngan@demo.test>, ông Bình — binh@demo.test', [('person', 'ngan@demo.test')]),
    ('To: Nguyễn Kim Ngân, Bình — binh@demo.test', []),
])
def test_independent_operands_language_and_counterevidence(reg, source, targets):
    reg.setup(source)
    reg('discover', '--doc', 'A')
    assert [(p['entity'], p['alias']) for p in reg.queue()] == targets


@pytest.mark.parametrize('body', [f'> {FIRM} (MHA).', f'DỰ THẢO\n{FIRM} (MHA).',
                                  f'----- Original Message -----\n{FIRM} (MHA).',
                                  f'=== Message 1 ===\n{FIRM} (MHA).', f'{FIRM} (MHA) — mã hàng.'])
def test_manual_quote_fragment_cannot_evade_context(reg, body):
    reg.setup(body)
    reg('propose', '--entity', '@firm', '--alias', 'MHA', '--doc', 'A', '--page', 1, '--quote', 'MHA',
        '--actor', 'author', '--reason', 'tiny excerpt', error='context')
    assert reg.queue() == []


def test_alias_inside_numbered_mail_not_applied_to_all_letters(reg):
    reg.setup(f'=== Message 1 ===\n{FIRM} (MHA).\n=== Message 2 ===\nMHA: Count = 30')
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    hit, = reg.edges('--message', 1)
    assert hit['message'] == '1' and hit['scope'] == 'message' and hit['issues'] == ['message_scope']
    assert not reg.edges('--message', 2)


def test_ir_and_alias_source_must_correspond(reg, tmp_path):
    from freehand import artifacts, document_ir
    src = reg.setup(f'Bên giao thầu (CĐT): {FIRM}.\nĐại diện CĐT: bà {PERSON}.')
    with artifacts.open_index(src) as (index, digest, _):
        ir = document_ir.build(index, document_ir.identity('A', 'pilot', digest))
    path = tmp_path / 'ir.json'
    path.write_text(json.dumps(ir), encoding='utf-8')
    assert reg('discover', '--doc', 'A', '--ir', path)['ir_sha256'] == document_ir.fingerprint(ir)
    edge, = reg.edges('--entity', '@person', '--relation', 'represents')
    assert edge['role_hints'] == [dict(entity='firm', page=1, line=1)] and not edge['targets']
    ir['blocks'][0]['text'] += ' changed'
    path.write_text(json.dumps(ir), encoding='utf-8')
    reg('discover', '--doc', 'A', '--ir', path, error='does not reproduce')


def test_attendees_are_not_the_legal_organizations_or_an_authority_clause(reg):
    reg.setup(f'Thành phần: Văn phòng: {PERSON} (Đại diện Bên A), ông An; '
              f'Nhà thầu: bà Mai Loan (Đại diện Nhà thầu, chỉ huy trưởng), ông Minh.\n'
              f'Chỉ Đại diện Chủ đầu tư và Đại diện Nhà thầu có thẩm quyền ký.\n'
              f'Chỉ đại diện {FIRM} được ký.\n'
              f'Nhà thầu: {PERSON} (người dự họp); {OTHER} (nhà cung cấp).')
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    assert sorted((e['subject'], e['relation'], e['target']) for e in reg.edges()) == [
        ('Mai Loan', 'represents', 'Nhà thầu'), (PERSON, 'represents', 'Bên A')]


@pytest.mark.parametrize('other,issue', [
    ('From: Minh Anh <ngan@demo.test>', 'shared_mailbox'),
    ('To: Nguyễn Kim Ngân <ngan-office@demo.test>', 'multiple_mailboxes'),
])
def test_contact_conflict_across_live_documents_only(reg, other, issue):
    reg.setup(f'From: {PERSON} <ngan@demo.test>')
    reg('discover', '--doc', 'A')
    p, = reg.queue()
    reg.setup(other, 'B', ns='elsewhere')
    reg('discover', '--doc', 'B', ns='elsewhere')
    assert reg.queue()[0]['can_accept']
    reg.setup(other, 'B')
    reg('discover', '--doc', 'B')
    assert issue in reg.edges('--doc', 'A')[0]['issues']
    assert issue in reg.queue('--doc', 'A')[0]['issues']
    decide(reg, p, error=issue)
    reg.setup('New version', 'B', replaces=1)
    assert reg.queue('--doc', 'A')[0]['can_accept']
    decide(reg, reg.queue('--doc', 'A')[0])
    assert not reg('entity', 'ngan@demo.test')['results']
    assert reg.edges('--doc', 'A')[0]['issues'] == []
    assert reg.edges('--history', '--doc', 'B', '--revision', '1')[0]['stale']
    reg('relationships', '--revision', '1', error='--doc')


def test_manual_selecting_one_quote_must_not_hide_a_competitor(reg):
    line = f'Chủ đầu tư (CĐT): {FIRM}.'
    reg.setup(f'{line}\nChủ đầu tư (CĐT): {OTHER}.')
    reg('propose', '--doc', 'A', '--entity', '@firm', '--alias', 'CĐT', '--quote', line,
        '--page', 1, '--actor', 'author', '--reason', 'only one clause', error='competing_entity')
    assert reg.queue() == reg.edges() == []


@pytest.mark.parametrize('sentence,alias', [
    (f'{FIRM} (BGT).\nViện Kỹ thuật (BGT).', 'BGT'),
    (f'{FIRM} (BGT).\nViện Kỹ thuật được gọi tắt là BGT.', 'BGT'),
    (f'Bên bán (Bên B): {FIRM}.\nBên B: {OTHER}.', 'Bên B'),
])
def test_other_operand_without_its_own_proposal_bars_implicit_resolution(reg, sentence, alias):
    reg.setup(sentence)
    reg('discover', '--doc', 'A')
    assert len(reg.edges('--name', alias)) == 2
    p, = reg.queue()
    assert not p['can_accept'] and p['issues']
    decide(reg, p, error='Cannot accept')


def test_manual_proposal_cannot_promote_an_employee_to_employer_or_invert_a_relation(reg):
    line = f'Bà {PERSON} đại diện cho {FIRM}.'
    reg.setup(line)
    for entity, alias in [('@person', FIRM), ('@firm', PERSON)]:
        reg('propose', '--doc', 'A', '--entity', entity, '--alias', alias, '--quote', line,
            '--page', 1, '--actor', 'author', '--reason', 'same line', error='non_identity_relation')
    assert reg.queue() == []


def test_pending_and_accepted_do_not_bypass_rejection_in_namespace(reg):
    for doc in ('A', 'B'):
        reg.setup(f'{FIRM} (MHA).', doc)
        reg('discover', '--doc', doc)
    a, b = reg.queue()
    decide(reg, a)
    assert reg.edges('--doc', 'A')[0]['active_name']
    decide(reg, b, 'reject')
    assert reg('entity', 'MHA', '--doc', 'A')['results'] == []
    edge, = reg.edges('--doc', 'A')
    assert edge['status'] == 'accepted' and not edge['active_name'] and 'rejected_pair' in edge['issues']
    decide(reg, reg.queue('--doc', 'B', '--history')[0], 'reopen')
    assert reg.edges('--doc', 'A')[0]['active_name']


@pytest.mark.parametrize('source', [
    'Chủ đầu tư (CĐT): Công ty khác.',
    f'Chủ đầu tư (CĐT): {FIRM}.\nRút lại cách gọi CĐT.',
    f'Chủ đầu tư (CĐT): {FIRM}.\nĐính chính: CĐT là {OTHER}.',
    f'=== Message 1 ===\nChủ đầu tư (CĐT): {FIRM}.',
])
def test_held_back_evidence_cannot_fall_back_to_a_different_manifest_entity(reg, source):
    reg.setup(source, extra={'catalog': 'CĐT'})
    reg('discover', '--doc', 'A')
    assert not reg.queue()
    reg('find', '--entity', 'CĐT', '--doc', 'A', error='Ambiguous entity')
    assert not reg('find', '--entity', '@catalog', '--doc', 'A')['results']


def test_domains_in_parentheses_do_not_name_organizations_or_compete_with_them(reg):
    reg.setup(f'Tư vấn giám sát (TVGS): {FIRM}.\n'
              'Thư từ tên miền @school.vn (Hội đồng), @lab.vn (TVGS) được dùng để giao dịch.')
    reg('discover', '--doc', 'A')
    alias, = reg.queue()
    assert alias['can_accept'] and alias['alias'] == 'TVGS'
    assert len(reg.edges()) == 1


@pytest.mark.parametrize('use_symbol', [False, True])
def test_apply_checks_local_redefinition_even_before_discover(reg, tmp_path, use_symbol):
    line = f'Chủ đầu tư (CĐT): {FIRM}.\nCĐT: Count = 35'
    reg.setup(line, extra={'catalog': 'CĐT'})
    path = tmp_path / 'input.json'
    data = json.loads(path.read_text())
    d, = data['documents']
    d['replaces'] = 1
    link = dict(concept='@size', value='35', page=1, quote='CĐT: Count = 35')
    d['links'] = [link]
    if use_symbol:
        d['symbols'] = {'x': 'CĐT'}
        link['symbol'] = 'x'
    else:
        link['entity'] = 'CĐT'
    path.write_text(json.dumps(data))
    before = (tmp_path / 'db').read_bytes()
    reg('apply', path, error='Ambiguous entity')
    assert (tmp_path / 'db').read_bytes() == before
    if use_symbol:
        d['symbols']['x'] = '@firm'
    else:
        link['entity'] = '@firm'
    path.write_text(json.dumps(data))
    reg('apply', path)
    assert reg('find', '--entity', '@firm')['results'][0]['value'] == '35'


@pytest.mark.parametrize('declaration,alias,relation', [
    ('{f} (Bên A).', 'Bên A', 'has_role'),
    ('Bên A là {f}.', 'Bên A', 'has_role'),
    ('Tại văn bản này, Bên cung ứng là {f}.', 'Bên cung ứng', 'has_role'),
    ('{f} sau đây được gọi là Bên bảo lãnh.', 'Bên bảo lãnh', 'has_role'),
    ('{f}, từ đây gọi là “Hội đồng”.', 'Hội đồng', 'has_role'),
    ('{f} (tên giao dịch: MH Group).', 'MH Group', 'same_as'),
    ('{f} có tên rút gọn là “Minh Hà”.', 'Minh Hà', 'same_as'),
    ('Trong tài liệu này, cụm từ “Phòng Kiểm định” chỉ {f}.', 'Phòng Kiểm định', 'same_as'),
    ('“Bên A” có nghĩa là {f}.', 'Bên A', 'has_role'),
    ('{f} (còn được gọi là Ban).', 'Ban', 'has_role'),
    ('{f} (trước đây gọi là Bên phân phối).', 'Bên phân phối', 'formerly_known_as'),
    ('{f} (hereafter known as "Quartz").', 'Quartz', 'same_as'),
])
def test_complete_role_boundaries_and_explicit_labels(reg, declaration, alias, relation):
    reg.setup(declaration.format(f=FIRM))
    reg('discover', '--doc', 'A')
    row, = reg.queue()
    assert (row['alias'], row['relation'], row['entity']) == (alias, relation, 'firm')
    assert not reg('entity', alias)['results']


@pytest.mark.parametrize('source', [
    'Bên A dự kiến là {f}.', 'Bên A sẽ là {f}.', 'Bên A chưa phải là {f}.',
    '{f} có tên viết tắt là MH và tên sản phẩm là PX.',
    'Nhân viên của {f} (Bên A).', '{f} được gọi là bên giao hàng chậm.',
    '{f} (Bên A) là ví dụ minh họa.', '{f} (Bên A) — dự kiến.',
    '{f} (Bên A).\nKhông còn dùng tên Bên A.',
    '{f} (tên cũ: MH).\nTên gọi MH đã bị rút lại.',
    '{f} (MHA).\nNgừng sử dụng tên viết tắt MHA.',
    '{f} (MHA).\nTên viết tắt MHA không còn được sử dụng.',
    '{f} (MHA).\nĐính chính: thay MHA bằng MHB.',
    '{f} (MHA).\nMHA không còn là tên viết tắt của {f}.',
    '{f} (MH).\nMH is not an alias of {f}.',
    '{f} (MH).\nThe alias MH has been withdrawn.',
])
def test_new_markers_do_not_outrun_withdrawals_and_conditionals(reg, source):
    reg.setup(source.format(f=FIRM))
    reg('discover', '--doc', 'A')
    assert not reg.queue()


@pytest.mark.parametrize('source,alias,relation', [
    ('Đơn vị tài trợ (Tài trợ đồng hành) – {f}.', 'Tài trợ đồng hành', 'has_role'),
    ('Bên tiếp nhận (Tài trợ chính): {f}.', 'Tài trợ chính', 'has_role'),
    ('{f}, sau đây gọi tắt là Công ty.', 'Công ty', 'same_as'),
    ('{f}, từ đây gọi tắt là Hội.', 'Hội', 'same_as'),
    ('{f}, also known as Minh Ha Online.', 'Minh Ha Online', 'same_as'),
    ('{f} hereafter called North Bridge.', 'North Bridge', 'same_as'),
    ('{f}, also known as a very good company.', None, None),
    ('{f}, also known as Minh Ha in some areas.', None, None),
    ('{f} được gọi là nơi đào tạo.', None, None),
    ('{f} (QR) được in trên thẻ ra vào.', None, None),
    ('{f} (ROI) cho thấy hiệu quả đầu tư.', None, None),
    ('{f} (MH) là một giả thuyết.', None, None),
    ('{f} (MH) in a hypothetical scenario.', None, None),
    ('{f} (Đối tác) chỉ là giả thiết.', None, None),
])
def test_bound_unquoted_aliases_and_exclude_codes_and_hypotheses(reg, source, alias, relation):
    reg.setup(source.format(f=FIRM))
    reg('discover', '--doc', 'A')
    assert [(r['alias'], r['relation']) for r in reg.queue()] == ([(alias, relation)] if alias else [])


@pytest.mark.parametrize('qualifier', ['có thẩm quyền', 'theo pháp luật', 'theo ủy quyền', 'hợp pháp'])
def test_representative_qualifier_is_not_a_principal(reg, qualifier):
    text = f'1.2. Nhà thầu (NT): {FIRM}. Đại diện {qualifier}: bà {PERSON}, Giám đốc dự án.'
    reg.setup(text)
    reg('discover', '--doc', 'A')
    edge, = reg.edges('--relation', 'represents')
    assert (edge['subject'], edge['target'], edge['targets']) == (PERSON, FIRM, ['firm'])
    assert edge['rule'] == 'party_representative' and edge['excerpt'] == text
    assert edge['status'] == 'observed' and not edge['active_name']
    assert not reg.edges('--relation', 'authorized_by')
    assert [row['alias'] for row in reg.queue()] == ['NT']


@pytest.mark.parametrize('prefix', [
    '', f'Nhà thầu (NT): {FIRM}.\n', f'Nhà thầu (NT): {FIRM}. Một mục khác. ',
    f'Nhà thầu (NT): {FIRM} và {OTHER}. ', f'Nhà thầu (NT): {FIRM}. Bên bán: {OTHER}. ',
    f'Nhà thầu (NT): {FIRM}.\n=== Thư 8 ===\n', 'Chủ đầu tư (CĐT): Công ty lạ. ',
])
def test_qualified_representative_must_not_guess_a_missing_principal(reg, prefix):
    reg.setup(prefix + f'Đại diện có thẩm quyền: bà {PERSON}.')
    reg('discover', '--doc', 'A')
    assert not reg.edges('--relation', 'represents')


def test_named_principal_outranks_coincidental_adjacency(reg):
    reg.setup(f'Nhà thầu (NT): {FIRM}. Đại diện theo ủy quyền của {OTHER}: bà {PERSON}.')
    reg('discover', '--doc', 'A')
    edge, = reg.edges('--relation', 'represents')
    assert edge['target'] == OTHER and edge['targets'] == ['other']
