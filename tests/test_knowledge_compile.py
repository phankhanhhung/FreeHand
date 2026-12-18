"""Source-pinned K drafts never publish bindings or carry author decisions across source changes."""
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import subprocess

import pytest

from freehand import cli, knowledge_compile as compiler
from test_efficiency import tiny_pdf


SOURCE = 'Panel: Count = 40\n| Record A | Minimum | 50 |\nNếu Count < Minimum thì Eligible = false.\nOther guidance.\n'
TERMS = dict(entities=[dict(id='a', type='Pilot', label='Panel', aliases=['Record A'])], concepts=[
    dict(id=k, type='Pilot', label=k.title(), property=k) for k in ('count', 'minimum', 'eligible')])
TYPES = {'@count': 'Int', '@minimum': 'Int', '@eligible': 'Bool'}


def read(f):
    return json.loads(f.read_text(encoding='utf-8'))


def write(f, data):
    f.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return f


def rows(folder):
    return [json.loads(line) for line in (folder / 'blocks.jsonl').read_text(encoding='utf-8').splitlines()]


@pytest.fixture
def reg(tmp_path, capsys):
    def run(*args, ns='case', error='', code=0):
        argv = ['knowledge', '--db', str(tmp_path / 'db'), '--namespace', ns, *map(str, args)]
        rc = cli.main(argv)
        out, err = capsys.readouterr()
        if error:
            assert rc == 1 and not out and error in err, (argv, out, err)
            return
        assert rc == code and not err, (argv, rc, out, err)
        return json.loads(out)
    return run


@pytest.fixture
def build(tmp_path, reg):
    source = tmp_path / 'record.txt'
    source.write_text(SOURCE, encoding='utf-8')

    def run(out, *args, **opts):
        return reg('compile', source, '--doc', 'record', '--module', 'screen', '--out', tmp_path / out, *args, **opts)
    return run


@pytest.fixture
def plan(build, tmp_path):
    assert build('scan')['validation'] == 'no_k'
    spec = dict(read(tmp_path / 'scan/plan.json'), **TERMS, types=TYPES, blocks={'1:4': {'nonformal': 'comment'}})
    return write(tmp_path / 'plan.json', spec)


@pytest.fixture
def runner(monkeypatch):
    # Exercise the CLI boundary without requiring a sibling kfoundation checkout in the harness CI.
    calls = []

    def run(argv, *, cwd, **opts):
        step = next(s for s in argv if s in ('quotes', 'fill', 'check'))
        calls.append(step)
        assert '--trust' not in argv and '--db' not in argv
        if step == 'quotes':
            assert Path(argv[-1]).is_file()
        if step == 'fill':
            (cwd / 'draft.k').write_text('module draft\nimport screen\n', encoding='utf-8')
        return subprocess.CompletedProcess(argv, 0, 'OK', '')

    monkeypatch.setattr(compiler.subprocess, 'run', run)
    return calls


def test_emit_reviewable_bundle(tmp_path, build, plan, runner):
    r = build('draft', '--plan', plan, '--ask', 'a.eligible')
    assert runner == ['quotes', 'fill', 'check'] and r['validation'] == 'checked'
    assert r['coverage'] == {'proposed': 3, 'nonformal': 1} and not r['published']
    assert r['laws'] == 1 and r['fact_sources'] == 2 and r['reused_links'] == 0
    out = Path(r['out'])
    assert 'has count: Int fixed' in (out / 'screen.k').read_text()
    links = read(out / 'manifest.json')['documents'][0]['links']
    assert [f['entity'] for f in links[:2]] == ['@a', '@a']
    law = links[2]['declaration'].split('/')[1]
    assert f'law {law}\n  for every x: Pilot\n  given x.count < x.minimum\n  states x.eligible = false' in (
        out / 'draft.k').read_text()
    assert [b['id'] for b in rows(out)] == ['1:1', '1:2', '1:3', '1:4']
    assert not (tmp_path / 'db').exists()
    build('draft', '--plan', plan, error='new output')


@pytest.mark.parametrize('update,error', [
    ({'sha256': 'wrong'}, 'must match'), ({'namespace': 'other'}, 'must match'),
    ({'doc': 'other'}, 'must match'), ({'module': 'other'}, 'must match'),
    ({'blocks': {'2:1': {'nonformal': 'heading'}}}, 'missing block'),
    ({'blocks': {'1:1': {'facts': [dict(entity='@a', concept='@count', value='4')]}}}, 'literal 4'),
    ({'blocks': {'1:3': {'laws': [dict(when=[['@count', '<', '99']], then=['@eligible', '=', 'false'])]}}},
     'literal 99'),
    ({'blocks': {'1:3': {'laws': [dict(when=[['@count', 'or', '0']], then=['@eligible', '=', 'false'])]}}},
     'Unknown operator'),
    ({'blocks': {'1:1': {'raw_k': 'unparsed'}}}, 'Unknown field'),
    ({'types': {'@count': 'Unknown'}}, 'Real'),
])
def test_invalid_annotations_leave_no_output(build, plan, tmp_path, update, error):
    write(plan, dict(read(plan), **update))
    build('invalid', '--plan', plan, error=error)
    assert not (tmp_path / 'invalid').exists() and not (tmp_path / 'db').exists()


def test_deltas_rebind_names_and_never_reuse_annotations(tmp_path, build, reg, plan, runner):
    build('first', '--plan', plan)
    # Registry acquires a homonym after the first build. A cached parse must not freeze the old entity ID.
    terms = dict(TERMS, entities=TERMS['entities'] + [dict(id='b', type='Pilot', label='Panel')])
    reg('apply', write(tmp_path / 'terms.json', dict(module='screen', **terms)))
    (tmp_path / 'record.txt').write_text(SOURCE.replace('50', '60') + 'New note\n', encoding='utf-8')
    build('invalid', '--plan', plan, error='must match')
    r = build('second', '--previous', tmp_path / 'first')
    assert r['delta'] == dict(unchanged=3, modified=1, new=1, reused_parse=2, removed=0)
    blocks = rows(Path(r['out']))
    assert 'Ambiguous' in blocks[0]['reason'] and blocks[1]['links'][0]['value'] == '60'
    assert blocks[3]['status'] == 'pending' and blocks[4]['status'] == 'pending'
    assert build('wrong-ns', '--previous', tmp_path / 'first', ns='other', error='Previous build') is None


def test_current_citations_round_trip_then_do_not_transfer_to_changed_source(tmp_path, build, reg, runner):
    source = tmp_path / 'record.txt'
    source.write_text('Reported figure: 40.\nDefinition of a count.', encoding='utf-8')
    doc = dict(id='record', path=source.name, symbols={'p': '@a'}, links=[
        dict(page=1, symbol='p', concept='@count', quote='Reported figure: 40.', value='40'),
        dict(page=1, concept='@count', quote='Definition of a count.', signature=dict(measure='observations'))])
    reg('apply', write(tmp_path / 'manifest.json', dict(module='screen', **TERMS, documents=[doc])))
    before = (tmp_path / 'db').read_bytes()
    first = build('first')
    assert first['reused_links'] == 2 and first['coverage'] == dict(registered_quote=2)
    assert reg('apply', tmp_path / 'first/manifest.json', '--dry-run')['documents'][0]['unchanged']
    source.write_text('Definition changed.', encoding='utf-8')
    second = build('second', '--previous', tmp_path / 'first')
    assert second['changed'] and second['reused_links'] == second['fact_sources'] == 0
    assert second['validation'] == 'no_k' and second['delta'] == dict(modified=1, removed=1)
    new_doc, = read(tmp_path / 'second/manifest.json')['documents']
    assert not new_doc['links'] and 'replaces' not in new_doc
    assert len(read(tmp_path / 'second/prior-links.json')) == 2 and (tmp_path / 'db').read_bytes() == before


def test_revised_source_cannot_use_its_own_previous_alias(tmp_path, build, reg, runner):
    source = tmp_path / 'record.txt'
    source.write_text('Panel is Team X.\nTeam X: Count = 40', encoding='utf-8')
    doc = dict(id='record', path=source.name, links=[])
    reg('apply', write(tmp_path / 'manifest.json', dict(module='screen', **TERMS, documents=[doc])))
    reg('propose', '--doc', 'record', '--entity', '@a', '--alias', 'Team X', '--quote', 'Panel is Team X.',
        '--page', 1, '--actor', 'author', '--reason', 'test')
    reg('review', 1, 'accept', '--version', 1, '--actor', 'reviewer', '--reason', 'test')
    assert build('first')['fact_sources'] == 1
    before = (tmp_path / 'db').read_bytes()
    source.write_text('A different panel.\nTeam X: Count = 40', encoding='utf-8')
    second = build('second', '--previous', tmp_path / 'first')
    assert second['validation'] == 'no_k' and second['fact_sources'] == 0
    assert 'Unknown entity' in rows(tmp_path / 'second')[1]['reason']
    assert (tmp_path / 'db').read_bytes() == before


def test_reports_validation_failure_and_keeps_diagnostics(tmp_path, build, plan):
    result = build('failed', '--plan', plan, '--kf', tmp_path / 'missing-kf', code=1)
    assert result['validation'] == 'failed' and not result['published']
    step, = read(tmp_path / 'failed/report.json')['checks']
    assert step['step'] == 'quotes' and step['error']
    assert not (tmp_path / 'failed/draft.k').exists() and not (tmp_path / 'db').exists()


def test_pdf_blocks_use_physical_page_and_exact_hash(tmp_path, reg):
    source = tmp_path / 'file.pdf'
    source.write_bytes(tiny_pdf())
    out = tmp_path / 'out'
    result = reg('compile', source, '--module', 'policy', '--doc', 'pdf', '--out', out)
    assert result['pages'] == 1 and result['sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
    block, = rows(out)
    assert block['id'] == '1:1' and block['text'] == 'Freehand indexed' and block['status'] == 'pending'


@pytest.mark.skipif(not os.environ.get('FREEHAND_TEST_KF'), reason='set FREEHAND_TEST_KF to a local kf executable')
def test_real_kf_checks_and_exposes_conflict(tmp_path, build, plan):
    kf = os.environ['FREEHAND_TEST_KF']
    r = build('valid', '--plan', plan, '--kf', kf, '--ask', 'a.eligible')
    assert r['validation'] == 'checked'
    source = tmp_path / 'record.txt'
    source.write_text(SOURCE + 'Panel: Count = 41\n', encoding='utf-8')
    write(plan, dict(read(plan), sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    r = build('conflict', '--plan', plan, '--kf', kf, code=1)
    assert r['validation'] == 'failed'
    last = read(tmp_path / 'conflict/report.json')['checks'][-1]
    assert last['step'] == 'fill' and last['exit_code'] == 1 and '41' in last['message'] and '40' in last['message']


def test_project_citations_onto_lines_only_if_unambiguous():
    blocks = compiler.blocks(3, 'Title\nKnown result\non two lines.\nTitle')
    links = [dict(page=3, quote='Title'), dict(page=3, quote='RESULT on TWO')]
    assert compiler.locate(blocks, links) == {'3:2': [links[1]], '3:3': [links[1]]}
    with pytest.raises(ValueError, match='physical page 3'):
        compiler.locate(blocks, [dict(page=3, quote='absent')])


@pytest.mark.parametrize('attachment', [None, 'screen/Upper', 'screen/Lower'])
@pytest.mark.parametrize('legacy', [False, True])
def test_roundtrip_single_signature_sharing_citation_with_multiple_laws(tmp_path, build, reg, attachment, legacy):
    (tmp_path / 'record.txt').write_text('Panel: Count = 40', encoding='utf-8')
    base = dict(concept='@count', page=1, quote='Panel: Count = 40')
    links = [dict(base, declaration=law) for law in ('screen/Lower', 'screen/Upper')]
    if not attachment:
        links.append(base)
    for link in links:
        if link.get('declaration') == attachment:
            link['signature'] = {'measure': 'panelSize'}
    doc = dict(id='record', path='record.txt', links=links)
    reg('apply', write(tmp_path / 'manifest.json', dict(module='screen', **TERMS, documents=[doc])))
    if legacy:
        # Earlier v2 snapshots retained only (concept, page, quote) and the document fingerprint.
        with sqlite3.connect(tmp_path / 'db') as db:
            db.execute('DROP TABLE IF EXISTS signature_declarations')
    original = (tmp_path / 'db').read_bytes()
    build('roundtrip')
    manifest = tmp_path / 'roundtrip/manifest.json'
    exported = read(manifest)['documents'][0]['links']
    assert exported == links
    assert reg('apply', manifest, '--dry-run')['documents'][0]['unchanged']
    assert (tmp_path / 'db').read_bytes() == original


def test_draft_declaration_does_not_erase_cited_observation(tmp_path, build, reg, runner):
    (tmp_path / 'record.txt').write_text('Panel: Count = 40', encoding='utf-8')
    link = dict(page=1, concept='@count', entity='@a', quote='Count = 40', value='40', declaration='draft/Review/g1')
    doc = dict(id='record', path='record.txt', links=[link])
    reg('apply', write(tmp_path / 'manifest.json', dict(module='screen', **TERMS, documents=[doc])))
    r = build('copied')
    assert r['reused_links'] == 1
    assert read(tmp_path / 'copied/manifest.json')['documents'][0]['links'] == [link]


def test_ambiguous_legacy_definition_with_invalid_fingerprint_stops_instead_of_guessing(tmp_path, reg, build):
    base = dict(concept='@count', page=1, quote='Panel: Count = 40')
    doc = dict(id='record', path='record.txt', links=[dict(base, declaration='screen/Low'),
               dict(base, declaration='screen/High', signature={'measure': 'observed'})])
    reg('apply', write(tmp_path / 'input.json', dict(module='screen', **TERMS, documents=[doc])))
    with sqlite3.connect(tmp_path / 'db') as db:
        db.execute('DROP TABLE IF EXISTS signature_declarations')
        db.execute("UPDATE documents SET signature='not the recorded fingerprint'")
    build('unreliable', error='Ambiguous legacy signature')
    assert not (tmp_path / 'unreliable').exists()


@pytest.mark.parametrize('text', ['||Panel|Count|40|', '|Panel|Count|40||', 'Panel\tCount\t40\t',
                                  '\tPanel\tCount\t40', '|Panel|Count|40|\t', 'Panel\t\tCount\t40'])
def test_extra_empty_columns_never_become_three_field_facts(text):
    assert compiler.automatic({'text': text}) is None


@pytest.mark.parametrize('text', ['|Panel|Count|40|', 'Panel | Count | 40', ' Panel\tCount\t40 '])
def test_three_nonempty_columns_still_parse(text):
    assert compiler.automatic({'text': text}) == {'facts': [dict(entity='Panel', concept='Count', value='40')]}


@pytest.mark.parametrize('quote,value', [('số dư −7', '7'), ('số dư -7', '7'), ('ngày 2026-01-01', '2026'),
                                         ('7,50 kg', '7'), ('mã A7', '7')])
def test_literal_cannot_be_part_of_a_larger_numeric_or_word_token(quote, value):
    with pytest.raises(ValueError, match='literal'):
        compiler.require_literal(quote, value)


def test_previous_parse_does_not_override_new_parser_rules(tmp_path, reg, build, runner):
    (tmp_path / 'record.txt').write_text('||Panel|Count|40|', encoding='utf-8')
    reg('apply', write(tmp_path / 'terms.json', dict(module='screen', **TERMS)))
    build('old')
    folder = tmp_path / 'old'
    report = read(folder / 'report.json')
    report.pop('parser_version', None)
    write(folder / 'report.json', report)
    # Simulate an older parser that dropped the first empty column.
    row, = rows(folder)
    row['interpretation'] = {'facts': [dict(entity='Panel', concept='Count', value='40')]}
    write(folder / 'blocks.jsonl', row)
    result = build('new', '--previous', folder)
    assert result['coverage'] == {'pending': 1} and result['fact_sources'] == 0
    assert not result['delta'].get('reused_parse') and not runner


OBSERVATIONS = ('Period | Successful | Eligible\nTrial | 34 | 40\nLater | 33 | 40\n\nMinimum sample\n35\n'
                'Nếu Count < Minimum thì Eligible = false.\nPanel: Count = 88\n')
SELECT = {'header': '1:1', 'key': {'Period': 'Trial'}, 'entity': '@a', 'columns': {'Successful': '@count'}}


@pytest.fixture
def mapped(tmp_path, capsys, reg, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path / 'home'))

    def prepare(text=OBSERVATIONS):
        src, ir = tmp_path / 'in.txt', tmp_path / 'ir.json'
        src.write_text(text, encoding='utf-8')
        assert cli.main(['document', 'extract', str(src), '--doc', 'record', '--namespace', 'case',
                         '--out', str(ir)]) == 0
        digest = json.loads(capsys.readouterr().out)['ir_sha256']
        args = ['compile', src, '--doc', 'record', '--module', 'screen', '--ir', ir]
        scan = tmp_path/'scan'
        result = reg(*args, '--out', scan)
        assert result['validation'] == 'no_k' and result['ir_sha256'] == digest
        assert result['fact_sources'] == result['laws'] == 0
        spec = dict(read(scan/'plan.json'), **TERMS, types=TYPES)
        assert spec['ir_sha256'] == digest
        return args, spec
    return prepare


def test_ir_map_selects_source_cells_and_generates_only_the_selected_rule(tmp_path, reg, runner, mapped):
    args, plan = mapped()
    plan['blocks'] = {'1:2': SELECT, '1:6': dict(label='Minimum sample', entity='@a', concept='@minimum'),
                      '1:7': dict(parse='rule')}
    out = tmp_path/'out'
    report = reg(*args, '--out', out, '--plan', write(tmp_path/'plan', plan))
    assert runner == ['quotes', 'fill', 'check'] and report['laws'] == 1
    assert report['fact_sources'] == 2 and report['coverage'] == {'pending': 4, 'proposed': 3}
    facts = read(out/'manifest.json')['documents'][0]['links']
    assert [(r['value'], r['quote']) for r in facts[:-1]] == [('34', 'Trial | 34 | 40'), ('35', 'Minimum sample 35')]
    assert facts[-1]['declaration'].startswith('draft/') and 'Count < Minimum' in facts[-1]['quote']
    assert [r['candidate'] for r in rows(out) if r['status'] == 'proposed'] == ['1:2#1', '1:6#1', '1:7#1']
    assert not (tmp_path / 'db').exists()


@pytest.mark.parametrize('change,error', [
    ({'key': {'Period': 'Later'}}, 'uniquely'), ({'header': '1:9'}, 'header ID'),
    ({'columns': {'Missing': '@count'}}, 'exact column'), ({'columns': {'Period': '@count'}}, 'keep the key'),
    ({'key': None}, 'single row key'), ({'columns': {'Successful': '@count', 'Eligible': '@count'}}, 'distinct'),
    ({'columns': {'Successful': 'Count'}}, 'concept ID'), ({'value': '40'}, 'Unknown field'),
    ({'facts': [{'value': '40'}]}, 'Unknown field'), ({'raw_k': 'module bad'}, 'Unknown field'),
])
def test_ir_selection_cannot_invent_or_replace_an_observation(tmp_path, reg, mapped, runner, change, error):
    args, plan = mapped()
    plan['blocks'] = {'1:2': dict(SELECT, **change)}
    reg(*args, '--out', tmp_path/'out', '--plan', write(tmp_path/'plan', plan), error=error)
    assert not (tmp_path/'out').exists() and not runner


@pytest.mark.parametrize('text,error', [
    (OBSERVATIONS.replace('Later', 'Trial'), 'uniquely'),
    (OBSERVATIONS.replace('Later', 'TRIAL'), 'uniquely'),
    (OBSERVATIONS.replace('34', '34.000'), 'plain unsigned'),
    (OBSERVATIONS.replace('34', '−34'), 'plain unsigned'),
    (OBSERVATIONS.replace('34', '34%'), 'plain unsigned'),
    (OBSERVATIONS.replace('34', ''), 'unambiguous'),
    (OBSERVATIONS.replace('Eligible', 'Successful'), 'unambiguous'),
    ('Tiêu chí tại trang 1\nĐề nghị thanh toán 34 triệu đồng.', 'Unsupported'),
    ('=== Thư 1 ===\nPanel: Count = 40', 'outside email'),
])
def test_ir_bindings_fail_on_ambiguous_rows_or_speech_acts(tmp_path, reg, mapped, runner, text, error):
    args, spec = mapped(text)
    spec['blocks'] = {'1:2': SELECT}
    reg(*args, '--out', tmp_path/'out', '--plan', write(tmp_path/'plan', spec), error=error)
    assert not runner and not (tmp_path/'out').exists()


def test_ir_replay_does_not_trust_cached_parser_or_hidden_registry_facts(tmp_path, reg, mapped, runner):
    args, plan = mapped('Panel: Count = 40')
    original = tmp_path/'prior'
    classic = args[:-2]
    classic_plan = {k: v for k, v in plan.items() if k != 'ir_sha256'}
    assert reg(*classic, '--out', original, '--plan', write(tmp_path/'classic', classic_plan))['fact_sources'] == 1
    reg(*args, '--out', tmp_path/'no-auto', '--previous', original)
    assert rows(tmp_path/'no-auto')[0]['status'] == 'pending'
    reg('apply', original/'manifest.json')
    result = reg(*args, '--out', tmp_path/'empty', '--previous', original)
    assert result['fact_sources'] == result['reused_links'] == 0
    plan['blocks']['1:1'] = {'parse': 'statement'}
    active = write(tmp_path/'plan', plan)
    result = reg(*args, '--out', tmp_path/'parsed', '--plan', active)
    assert result['fact_sources'] == 1 and result['reused_links'] == 0
    reg(*classic, '--out', tmp_path/'unbound', '--plan', active, error='ir_sha256')
    write(active, dict(plan, ir_sha256='another'))
    reg(*args, '--out', tmp_path/'wrong', '--plan', active, error='fingerprint')
    data = read(args[-1])
    data['blocks'][0]['text'] = 'Panel: Count = 55'
    write(args[-1], data)
    reg(*args, '--out', tmp_path/'altered', error='does not reproduce')


def test_reviewed_role_resolved_only_in_the_source_doc_and_hash(tmp_path, reg, runner):
    source = tmp_path / 'record.txt'
    source.write_text('Chủ đầu tư (CĐT): Panel.\nCĐT: Count = 40', encoding='utf-8')
    docs = [dict(id=doc, path=source.name, links=[]) for doc in ('record', 'other')]
    reg('apply', write(tmp_path / 'manifest.json', dict(module='screen', **TERMS, documents=docs)))
    reg('discover', '--doc', 'record')
    reg('review', 1, 'accept', '--version', 1, '--actor', 'reviewer', '--reason', 'test')
    before = (tmp_path / 'db').read_bytes()
    result = reg('compile', source, '--doc', 'record', '--out', tmp_path / 'first')
    assert result['fact_sources'] == 1 and runner == ['quotes', 'fill', 'check']
    assert rows(tmp_path / 'first')[1]['links'][0]['entity'] == '@a'
    cite, = rows(tmp_path / 'first')[1]['entity_resolution']
    assert (cite['proposal'], cite['version'], cite['page'], cite['line']) == (1, 2, 1, 1)
    assert cite['entity'] == '@a' and cite['relation'] == 'has_role' and cite['spelling'] == 'CĐT'
    assert cite['sha256'] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert cite['excerpt'] == 'Chủ đầu tư (CĐT): Panel.'
    assert reg('compile', source, '--doc', 'other', '--out', tmp_path / 'two')['fact_sources'] == 0
    assert 'Unknown entity' in rows(tmp_path / 'two')[1]['reason']
    assert not [r for r in reg('suggest', source)['results'] if r['name'] == 'CĐT']
    assert [r for r in reg('suggest', source, '--doc', 'record')['results'] if r['name'] == 'CĐT']
    source.write_text('CĐT is someone else.\nCĐT: Count = 40', encoding='utf-8')
    reg('suggest', source, '--doc', 'record', error='Source changed')
    previous = reg('compile', source, '--doc', 'record', '--out', tmp_path / 'three', '--previous', tmp_path / 'first')
    assert previous['changed'] and previous['fact_sources'] == 0
    assert 'entity_resolution' not in rows(tmp_path / 'three')[1]
    assert rows(tmp_path / 'three')[1]['reused_parse'] and 'Unknown entity' in rows(tmp_path / 'three')[1]['reason']
    assert (tmp_path / 'db').read_bytes() == before


def test_conflicting_unreviewed_role_cannot_fall_back_to_manifest_entity(tmp_path, reg, runner):
    file = tmp_path / 'A.txt'
    file.write_text('Chủ đầu tư (CĐT): Panel.\nCĐT: Count = 40', encoding='utf-8')
    spec = dict(module='screen', concepts=TERMS['concepts'],
                entities=TERMS['entities'] + [dict(id='other', type='Pilot', label='CĐT')],
                documents=[dict(id='A', path=file.name, links=[])])
    reg('apply', write(tmp_path / 'manifest.json', spec))
    reg('discover', '--doc', 'A')
    assert reg('compile', file, '--doc', 'A', '--out', tmp_path / 'build')['fact_sources'] == 0
    assert 'Ambiguous entity' in rows(tmp_path / 'build')[1]['reason']
    assert runner == []


@pytest.mark.parametrize('register', [False, True])
def test_fresh_compilation_must_detect_local_redefinition_before_discover(tmp_path, reg, runner, register):
    src = tmp_path / 'input.txt'
    src.write_text('Bên mua (CĐT): Panel.\nCĐT: Count = 41', encoding='utf-8')
    spec = dict(module='screen', concepts=TERMS['concepts'],
                entities=TERMS['entities'] + [dict(id='other', type='Pilot', label='CĐT')],
                documents=[dict(id='A', path=src.name, links=[])] if register else [])
    reg('apply', write(tmp_path / 'manifest.json', spec))
    before = (tmp_path / 'db').read_bytes()
    assert reg('compile', src, '--doc', 'A', '--out', tmp_path / 'build')['fact_sources'] == 0
    block = rows(tmp_path / 'build')[1]
    assert block['status'] == 'pending' and 'Ambiguous entity' in block['reason']
    assert runner == [] and before == (tmp_path / 'db').read_bytes()


@pytest.mark.parametrize('text,line,selection,error', [
    ('Period | Khối lượng tạm tính | Eligible\nTrial | 34 | 40', '1:2',
     dict(SELECT, columns={'Khối lượng tạm tính':'@count'}), 'estimated or proposed'),
    ('Period | Successful | Status\nTrial | 34 | Ước tính', '1:2', SELECT, 'estimated or proposed'),
    ('Period | Successful | Status\nTrial | 34 | đề nghị chấp thuận', '1:2', SELECT, 'estimated or proposed'),
    ('DỰ THẢO\nPeriod | Successful | Eligible\nTrial | 34 | 40', '1:3',
     dict(SELECT, header='1:2'), 'whole, directly stated'),
    ('Dự thảo:\nPanel: Count = 35', '1:2', {'parse':'statement'}, 'whole, directly stated'),
    ('Số lượng dự kiến\n35', '1:2', dict(label='Số lượng dự kiến', entity='@a', concept='@count'), 'unambiguous'),
])
def test_semantic_context_blocks_numeric_projection(tmp_path, reg, mapped, runner, text, line, selection, error):
    args, plan = mapped(text)
    plan['blocks'] = {line: selection}
    reg(*args, '--out', tmp_path/'out', '--plan', write(tmp_path/'plan', plan), error=error)
    assert not runner and not (tmp_path/'out').exists()


def test_only_the_selected_unqualified_column_can_be_projected(tmp_path, reg, mapped, runner):
    args, plan = mapped('Period | Successful | Khối lượng tạm tính\nTrial | 34 | 40')
    plan['blocks'] = {'1:2': SELECT}
    out = tmp_path/'checked'
    r = reg(*args, '--out', out, '--plan', write(tmp_path/'plan', plan))
    assert r['fact_sources'] == 1 and runner == ['quotes', 'fill', 'check']
    docs = read(out/'manifest.json')['documents']
    assert [v['value'] for v in docs[0]['links']] == ['34']
