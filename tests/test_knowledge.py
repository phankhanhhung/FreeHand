"""Local multi-document registries and the text boundary to kf. No network or external K installation."""
import hashlib
import json
from pathlib import Path

import pytest

from freehand import cli
from test_efficiency import tiny_pdf


@pytest.fixture
def call(tmp_path, capsys):
    def run(*args, error=None, raw=False):
        result = cli.main(['knowledge', '--db', str(tmp_path / 'links.sqlite'), *map(str, args)])
        out, err = capsys.readouterr()
        if error:
            assert result == 1 and not out and error in err, (result, out, err)
            return err
        assert result == 0 and not err, err
        return out if raw else json.loads(out)
    return run


@pytest.fixture
def manifest(tmp_path):
    (tmp_path / 'a.txt').write_text('Hồ sơ 17: tối thiểu 30.\n' + 'x' * 12500 + '\nObserved: 40.', encoding='utf-8')
    (tmp_path / 'b.txt').write_text('Report 17: minimum 50.\nCount: 40.', encoding='utf-8')
    return {
        'module': 'policy',
        'entities': [{'id': 'pilot17', 'label': 'Hồ sơ 17', 'type': 'Pilot', 'aliases': ['Report 17']}],
        'concepts': [
            {'id': 'size', 'type': 'Pilot', 'property': 'count', 'label': 'Observed', 'aliases': ['Count']},
            {'id': 'min_n', 'type': 'Pilot', 'property': 'minimum', 'label': 'Minimum', 'aliases': ['Tối thiểu']},
        ],
        'relations': [{'source': '@min_n', 'relation': 'related', 'target': '@size'}],
        'documents': [
            {'id': 'A', 'path': 'a.txt', 'symbols': {'p': 'HỒ SƠ  17'}, 'links': [
                {'page': 1, 'concept': 'Observed', 'symbol': 'p', 'value': '40', 'quote': 'Observed: 40.'},
                {'page': 1, 'concept': 'Tối thiểu', 'symbol': 'p', 'value': '30', 'quote': 'tối thiểu 30.'},
            ]},
            {'id': 'B', 'path': 'b.txt', 'symbols': {'q': 'Report 17'}, 'links': [
                {'page': 1, 'concept': 'Count', 'symbol': 'q', 'value': '40', 'quote': 'Count: 40.'},
                {'page': 1, 'concept': 'Minimum', 'symbol': 'q', 'value': '50', 'quote': 'minimum 50.'},
            ]},
        ]
    }


def write(tmp_path: Path, data: dict) -> Path:
    f = tmp_path / 'index.json'
    f.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return f


def test_link_two_local_names_and_keep_conflicting_values(call, manifest, tmp_path):
    f = write(tmp_path, manifest)
    assert call('apply', f, '--dry-run')['dry_run']
    assert not (tmp_path / 'links.sqlite').exists()
    assert call('apply', f)['terms'] == 3
    assert (tmp_path / 'links.sqlite').stat().st_mode & 0o077 == 0
    assert all(d['unchanged'] for d in call('apply', f)['documents'])
    assert call('entity', 'report 17')['results'][0]['id'] == 'pilot17'
    assert call('concept', '@size')['results'][0]['relations'] == [
        dict(source='min_n', relation='related', target='size')]
    matches = call('find', '--entity', '@pilot17', '--concept', 'Minimum')['results']
    assert [(m['doc'], m['symbol'], m['value']) for m in matches] == [('A', 'p', '30'), ('B', 'q', '50')]
    digest = hashlib.sha256((tmp_path / 'a.txt').read_bytes()).hexdigest()
    assert [m['entity'] for m in call('find', '--sha256', digest)['results']] == ['pilot17'] * 2
    out = call('form', '--ask', 'pilot17.pass_gate', raw=True)
    assert out.count('let pilot17: Pilot') == 1 and out.count('pilot17.count = 40') == 2
    assert f'pilot17.minimum = 30 -- A@1 p.1 sha256:{digest} "tối thiểu 30."' in out
    assert 'pilot17.minimum = 50 -- B@1' in out and out.endswith('hoi: pilot17.pass_gate\n')
    assert 'minimum = 50' not in call('form', '--doc', 'A', raw=True)
    assert '##' not in out
    assert len(call('find')['results']) == 4
    assert call('find', '--limit', 1)['next_offset'] == 1
    assert len(call('find', '--offset', 3)['results']) == 1
    call('find', '--limit', 0, error='limit')


def test_name_collisions_never_choose_or_infer_identity(call, manifest, tmp_path):
    call('apply', write(tmp_path, manifest))
    extra = {'module': 'policy', 'entities': [{'id': 'other', 'label': 'Hồ sơ 17', 'type': 'Pilot'}],
             'concepts': [{'id': 'floor', 'label': 'Minimum', 'type': 'Other', 'property': 'limit'}]}
    call('apply', write(tmp_path, extra))
    assert len(call('entity', 'Hồ sơ 17')['results']) == 2
    call('find', '--entity', 'Hồ sơ 17', error='Ambiguous entity')
    call('apply', write(tmp_path, manifest), error='Ambiguous entity')
    call('find', '--concept', 'minimum', error='Ambiguous concept')
    assert call('find', '--entity', '@other')['results'] == []
    assert len(call('find', '--entity', '@pilot17')['results']) == 4
    found = call('suggest', tmp_path / 'a.txt')['results']
    assert {m['id'] for m in found if m['kind'] == 'entity'} == {'pilot17', 'other'}
    assert len(call('find')['results']) == 4
    call('apply', write(tmp_path, {'module': 'new'}), error='separate registry')
    extra['entities'][0]['type'] = 'Changed'
    call('apply', write(tmp_path, extra), error='do not redefine')


def test_rollback_wrong_quote_and_skip_historical_data(call, manifest, tmp_path):
    call('apply', write(tmp_path, manifest))
    update = manifest['documents'][1]
    (tmp_path / 'b.txt').write_text('Report 17: minimum 75.\nCount: 40.', encoding='utf-8')
    call('source', '--doc', 'B', '--page', 1, error='SHA-256 mismatch')
    manifest['entities'][0]['aliases'].append('new alias')
    call('apply', write(tmp_path, manifest), error='quote not found')
    assert not call('entity', 'new alias')['results']
    update['links'][1].update(value='75', quote='minimum 75.')
    call('apply', write(tmp_path, manifest), error='requires replaces=1')
    update['replaces'] = 1
    call('apply', write(tmp_path, manifest), '--dry-run')
    assert 'minimum = 50' in call('form', raw=True)
    call('apply', write(tmp_path, manifest))
    assert len(call('documents')['results']) == 2 and len(call('documents', '--history')['results']) == 3
    assert len(call('find', '--doc', 'B', '--history')['results']) == 4
    assert 'minimum = 50' not in call('form', raw=True)
    assert 'minimum = 75' in call('form', raw=True)
    call('source', '--doc', 'B', '--page', 1, '--revision', 1, error='SHA-256 mismatch')
    assert '75.' in call('source', '--doc', 'B', '--page', 1, raw=True)


def test_pdf_declaration_retrieval_and_source_pinning(call, manifest, tmp_path):
    (tmp_path / 'report.pdf').write_bytes(tiny_pdf())
    link = {'concept': '@min_n', 'declaration': 'policy/Enough', 'page': 1, 'quote': 'Freehand indexed'}
    pdf = {'id': 'rule', 'path': 'report.pdf', 'links': [link]}
    manifest['documents'] = [pdf]
    call('apply', write(tmp_path, manifest))
    row, = call('find', '--declaration', 'policy/Enough', '--page', 1)['results']
    assert row['quote'] == 'Freehand indexed' and row['entity'] is None
    assert call('source', '--doc', 'rule', '--page', 1, raw=True).strip() == row['quote']
    call('form', error='No matching facts')
    link['page'] = 2
    call('apply', write(tmp_path, manifest), error='No physical page')
    pdf['sha256'] = '0' * 64
    call('apply', write(tmp_path, manifest), error='SHA-256 mismatch')


@pytest.mark.parametrize('change,error', [
    ({'symbol': 'missing'}, 'declared document symbol'), ({'value': '40\nchon x=1'}, 'single-line'),
    ({'value': '40 -- ignored'}, 'delimiter'), ({'value': '?'}, 'delimiter'), ({'page': True}, 'page'),
    ({'quote': 'tối thiểu 30.'}, 'quote not found'), ({'concept': 'observ'}, 'Unknown concept'),
    ({'fake': 1}, 'Unknown field'), ({'entity': 'Report 17'}, 'one declared'),
])
def test_bad_second_source_cannot_commit_first(call, manifest, tmp_path, change, error):
    manifest['documents'][1]['links'][0].update(change)
    call('apply', write(tmp_path, manifest), error=error)
    call('apply', write(tmp_path, {'module': 'policy'}))
    assert not call('entity')['results'] and not call('documents')['results']


def test_mismatched_types_and_duplicate_json_keys(call, manifest, tmp_path):
    manifest['entities'][0]['type'] = 'Patient'
    call('apply', write(tmp_path, manifest), error='Incompatible types')
    f = tmp_path / 'duplicate.json'
    f.write_text('{"module":"a", "module":"b"}', encoding='utf-8')
    call('apply', f, error='Duplicate JSON field')


def test_inspect_renamed_new_changed_and_historical_files_without_rebinding(call, manifest, tmp_path):
    call('apply', write(tmp_path, manifest))
    initial = call('documents', '--history')
    a = tmp_path / 'a.txt'
    copy = tmp_path / 'renamed.txt'
    copy.write_bytes(a.read_bytes())
    match, = call('inspect', copy)['results']
    assert match['current'] and match['same_content'] and not match['same_path']
    assert match['doc'] == 'A' and match['revision'] == 1 and match['links'] == 2
    new = tmp_path / 'next.txt'
    new.write_text('Unregistered source', encoding='utf-8')
    assert call('inspect', new)['results'] == []
    by_id, = call('inspect', new, '--doc', 'A')['results']
    assert by_id['current'] and not by_id['same_content'] and not by_id['same_path']
    a.write_bytes(a.read_bytes() + b'\nnew terms')
    edited, = call('inspect', a)['results']
    assert edited['same_path'] and not edited['same_content']
    assert initial == call('documents', '--history')
    manifest['documents'][0]['replaces'] = 1
    call('apply', write(tmp_path, manifest))
    result = call('inspect', copy, '--doc', 'A', '--limit', 1)
    assert result['results'][0]['revision'] == 2 and not result['results'][0]['same_content']
    old, = call('inspect', copy, '--doc', 'A', '--offset', result['next_offset'])['results']
    assert old['revision'] == 1 and old['current_revision'] == 2
    assert old['same_content'] and not old['current']


def test_inspect_reports_all_ids_even_without_links(call, tmp_path):
    pdf = tmp_path / 'a.pdf'
    pdf.write_bytes(tiny_pdf())
    docs = [{'id': key, 'path': pdf.name, 'links': []} for key in ('one', 'two')]
    call('apply', write(tmp_path, {'module': 'policy', 'documents': docs}))
    result = call('inspect', pdf)
    assert result['module'] == 'policy' and result['pages'] == 1
    assert result['sha256'] == hashlib.sha256(pdf.read_bytes()).hexdigest()
    assert [(r['doc'], r['links']) for r in result['results']] == [('one', 0), ('two', 0)]
    assert call('find')['results'] == []
