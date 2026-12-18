"""Reviewed semantic signatures must never rewrite an observation or execute a source formula."""
import json

import pytest

from freehand import cli, knowledge_alignment as alignment

PERCENT = dict(measure='adoption', value_type='Real', unit='percent', period='pilot',
               scope=['day', 'night'], exclusions=['training'], formula='100 * successful / eligible')
FRACTION = dict(PERCENT, unit='fraction', formula='successful / eligible')


def compare(left, right):
    return alignment.compare(dict(k_type='Pilot', signature=left), dict(k_type='Pilot', signature=right))


@pytest.mark.parametrize('change,expected', [
    ({'formula': 'successful / eligible × 100'}, 'equivalent'),
    (FRACTION, 'convertible'),
    ({'unit': 'basis_points', 'formula': '10000 * successful/eligible'}, 'convertible'),
    ({'value_type': 'Int'}, 'distinct'),
    ({'period': 'followup'}, 'distinct'),
    ({'measure': 'completion'}, 'distinct'),
    ({'formula': '100 * successful / total'}, 'distinct'),
    ({'formula': '100 * incomplete / eligible'}, 'distinct'),
    ({'exclusions': []}, 'undetermined'),
    ({'unit': 'fraction'}, 'undetermined'),
    ({'formula': 'bad()'}, 'undetermined'),
    ({'scope': ['night']}, 'broader'),
    ({'scope': ['day', 'night', 'weekend']}, 'narrower'),
    ({'scope': ['weekend', 'night']}, 'overlapping'),
    ({'scope': ['weekend']}, 'distinct'),
])
def test_considers_more_than_labels(change, expected):
    assert compare(PERCENT, dict(PERCENT, **change))['relation'] == expected


def test_unknown_is_not_an_empty_set():
    partial = PERCENT.copy()
    del partial['exclusions']
    result = compare(PERCENT, partial)
    assert result['missing'] == ['right.exclusions'] and result['relation'] == 'undetermined'


@pytest.fixture
def reg(tmp_path, capsys):
    def run(*args, ns='case', raw=False, error=None):
        cmd = ['knowledge', '--db', str(tmp_path / 'data.sqlite'), '--namespace', ns]
        code = cli.main(cmd + list(map(str, args)))
        out, err = capsys.readouterr()
        if error:
            assert code == 1 and not out and error in err, (out, err)
            return
        assert code == 0 and not err, err
        return out if raw else json.loads(out)
    return run


def write(tmp_path, right=FRACTION, *, revision=0, quote='Adoption rate', ns='case'):
    data = {'module': 'policy', 'concepts': [], 'documents': []}
    for label, key, spec in [('Mức áp dụng', 'ap_dung', PERCENT), (quote, 'adoption', right)]:
        data['concepts'].append(dict(id=key, type='Pilot', label=label))
        path = tmp_path / (ns + key + '.txt')
        path.write_text(label, encoding='utf-8')
        doc = dict(id=key, path=path.name, links=[dict(page=1, concept='@' + key, signature=spec, quote=label)])
        if key == 'adoption':
            doc['replaces'] = revision
        data['documents'].append(doc)
    manifest = tmp_path / 'input.json'
    manifest.write_text(json.dumps(data), encoding='utf-8')
    return manifest


def decide(reg, key, action='accept', version=1, **kwargs):
    return reg('review-alignment', key, action, '--actor', 'reviewer', '--version', version,
               '--reason', 'verified definitions', **kwargs)


def test_compare_review_proof_and_stale_source(reg, tmp_path):
    manifest = write(tmp_path)
    reg('apply', manifest, '--dry-run')
    reg('apply', manifest)
    assert reg('apply', manifest)['documents'][1]['unchanged']
    assert len(reg('signatures')['results']) == 2
    assert reg('signatures', '--doc', 'adoption')['results'][0]['signature'] == FRACTION
    assert reg('align', 1)['results'][0]['relation'] == 'convertible'
    assert not reg('alignments')['results']
    pair, = reg('align', 2, 1, '--queue')['results']
    assert pair['scales'] == [100, 1] and pair['status'] == 'pending'
    assert reg('align', 1, '--queue')['results'] == [pair]
    assert len(reg('alignments')['results']) == 1
    code = reg('rate-proof', pair['id'], raw=True)
    assert 'states 100 * x.target = 1 * x.source' in code and 'successful' not in code
    decide(reg, pair['id'])
    decide(reg, pair['id'], error='stale')
    assert reg('alignments')['results'][0]['status'] == 'accepted'
    assert reg('history')['results'][0]['actor'] == 'reviewer'
    reg('form', error='No matching facts')
    decide(reg, pair['id'], 'reopen', version=2)
    (tmp_path / 'caseadoption.txt').write_text('changed', encoding='utf-8')
    decide(reg, pair['id'], version=3, error='Source changed')
    # The same bytes, but the author corrected a definition: a new revision is required.
    reg('apply', write(tmp_path, PERCENT), error='requires replaces=1')
    reg('apply', write(tmp_path, PERCENT, revision=1))
    assert not reg('alignments')['results'] and reg('alignments', '--history')['results'][0]['stale']
    decide(reg, pair['id'], version=3, error='Superseded')
    reg('rate-proof', pair['id'], error='comparable rate pair')
    assert reg('align', 1)['results'][0]['relation'] == 'equivalent'


def test_escaping_no_execution_and_insufficient_information(reg, tmp_path):
    reg('apply', write(tmp_path, {'measure': 'adoption'}, quote='<script>alert(1)</script>'))
    pair, = reg('align', 1, '--queue')['results']
    assert pair['relation'] == 'undetermined'
    decide(reg, pair['id'], error='undetermined')
    sheet = reg('alignments', '--html', raw=True)
    assert '<script>' not in sheet and '&lt;script&gt;' in sheet and 'default-src' in sheet
    reg('rate-proof', pair['id'], error='comparable rate pair')
    decide(reg, pair['id'], 'reject')
    assert reg('align', 1, '--queue')['results'][0]['status'] == 'rejected'


def test_namespace_boundaries_and_existing_distinction(reg, tmp_path):
    f = write(tmp_path)
    reg('apply', f)
    data = json.loads(f.read_text())
    data['relations'] = [dict(source='@ap_dung', target='@adoption', relation='distinct')]
    f.write_text(json.dumps(data))
    reg('apply', f, ns='other')
    assert reg('align', 3, '--queue', ns='other')['results'][0]['relation'] == 'undetermined'
    reg('align', 1, 3, error='current signature IDs')
    assert not reg('alignments')['results']
    assert reg('align', 1)['results'][0]['relation'] == 'convertible'
    decide(reg, 1, error='Missing alignment')


def test_bad_signatures_are_rejected_atomically(reg, tmp_path):
    reg('apply', write(tmp_path, {'scope': []}), error='scope')
    reg('apply', write(tmp_path, {'measure': 'x', 'unsupported': 42}), error='signature fields')
    reg('apply', write(tmp_path))
    reg('apply', write(tmp_path, {'formula': 'x\nask y'}), error='single-line')
    assert len(reg('signatures')['results']) == 2


def test_current_decisions_filter_and_changed_relation_invalidates_review(reg, tmp_path):
    f = write(tmp_path)
    reg('apply', f)
    pair, = reg('align', 1, '--queue')['results']
    decide(reg, pair['id'])
    assert reg('align', 1)['results'][0]['status'] == 'accepted'
    assert reg('alignments', '--concept', 'Mức áp dụng', '--status', 'accepted')['results'][0]['id'] == pair['id']
    assert not reg('alignments', '--status', 'pending')['results']
    spec = {'module': 'policy', 'relations': [dict(source='@ap_dung', target='@adoption', relation='distinct')]}
    f.write_text(json.dumps(spec))
    reg('apply', f)
    assert not reg('alignments', '--status', 'accepted')['results']
    assert reg('alignments', '--history')['results'][0]['stale']
    reg('rate-proof', pair['id'], error='comparable rate pair')


def test_no_proof_after_rejection_or_changed_bytes(reg, tmp_path):
    reg('apply', write(tmp_path))
    pair, = reg('align', 1, '--queue')['results']
    (tmp_path / 'caseadoption.txt').write_text('another version')
    reg('rate-proof', pair['id'], error='Source changed')
    decide(reg, pair['id'], action='reject')
    reg('rate-proof', pair['id'], error='rejected')


def test_page_after_status_concept_and_stale_filter(reg, tmp_path):
    f = write(tmp_path)
    data = json.loads(f.read_text())
    for i in range(5):
        name = f'other{i}'
        data['concepts'].append(dict(id=name, type='Pilot', label=name))
        data['documents'].append(dict(id=name, path='caseadoption.txt', links=[
            dict(page=1, quote='Adoption rate', concept='@' + name, signature=PERCENT)]))
    f.write_text(json.dumps(data))
    reg('apply', f)
    pairs = reg('align', 1, '--queue')['results']
    decide(reg, pairs[1]['id'], 'reject')
    f.write_text(json.dumps(dict(module='policy', relations=[
        dict(source='@ap_dung', target='@adoption', relation='distinct')])))
    reg('apply', f)
    page = reg('alignments', '--status', 'pending', '--limit', 2)
    assert [p['rhs'] for p in page['results']] == [4, 5] and page['next_offset'] == 2
    last = reg('alignments', '--status', 'pending', '--limit', 2, '--offset', 2)
    assert [p['rhs'] for p in last['results']] == [6, 7] and 'next_offset' not in last
    only, = reg('alignments', '--concept', '@other4', '--limit', 1)['results']
    assert only['rhs'] == 7
    assert reg('alignments', '--status', 'pending', '--history')['results'][0]['stale']
    assert 'other4' in reg('alignments', '--html', '--limit', 1, raw=True)


def test_exact_lookup_does_not_materialize_entire_catalog(reg, tmp_path, monkeypatch):
    reg('apply', write(tmp_path))
    reg('align', 1, 2, '--queue')
    original = alignment.signatures
    selections = []

    def capture(*args, **kwargs):
        selections.append(kwargs.get('ids'))
        return original(*args, **kwargs)

    monkeypatch.setattr(alignment, 'signatures', capture)
    reg('align', 2, 1)
    reg('rate-proof', 1, raw=True)
    assert selections == [{1, 2}, {1, 2}]


def test_benchmark_fixture_repeatable_without_clock_thresholds():
    import runpy
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / 'scripts/knowledge_benchmark.py'
    bench = runpy.run_path(str(script))
    first, second = bench['bench'](24, 2), bench['bench'](24, 1)
    for key in ('first_page', 'exact_pair', 'detail'):
        assert len(first[key]['samples_ms']) == 2
        assert first[key]['output_sha256'] == second[key]['output_sha256']
    assert all(r['expected'] == r['observed'] for r in bench['definitions']().values())
    assert bench['score']({(0, 'NT')}, {(1, 'NT')})['correct'] == 0
