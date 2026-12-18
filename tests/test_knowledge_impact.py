"""Offline graph previews must not approve K, skip queries on replay, or borrow today's module for yesterday."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from freehand import cli, knowledge_impact as impact


def write(path, data):
    path.write_bytes(json.dumps(data).encode())
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundle(path, *, doc='sample', value='40', quote='A: Count = 40', asks=('a.pass_', 'a.count', 'a.other')):
    path.mkdir()
    identity = dict(namespace='case', doc=doc, module='policy', sha256=impact.digest(quote.encode()))
    files = {'policy.k': 'module policy\n', 'draft.k': 'module draft\nimport policy\n'}
    for name, text in files.items():
        (path / name).write_bytes(text.encode())
    index = dict(identity=identity, format=1, files={k: impact.digest(v.encode()) for k, v in files.items()},
                 facts={'a.count': [dict(page=1, concept='@count', value=value, quote=quote)]}, rule_sources={},
                 rules={'policy/Double': dict(inputs=['count'], outputs=['score'], sha256='1'),
                        'policy/Pass': dict(inputs=['score'], outputs=['pass_'], sha256='2')},
                 premises={'draft/Review/g1': 'a.count'}, questions=list(asks),
                 lines={'1:1': [identity['sha256'], 'proposed']})
    save(path, index)
    return index


def save(path, index):
    stamp = write(path / 'impact.json', index)
    write(path / 'report.json', dict(index['identity'], validation='checked', impact_sha256=stamp))


def test_preview_multihop_before_after_and_unmodeled_text(tmp_path, monkeypatch):
    a, b = tmp_path / 'a', tmp_path / 'b'
    left = bundle(a)
    right = bundle(b, value='55', quote='A: Count = 55', asks=('a.pass_', 'a.other', 'a.score'))
    right['lines']['1:2'] = ['new hash', 'pending']
    save(b, right)
    monkeypatch.setattr(impact, 'invoke', lambda *args, **opts: pytest.fail('preview must not invoke kf'))
    report = impact.compare(a, b, None)
    assert not report['replayed'] and report['before'] == left['identity']
    assert report['changes']['facts']['a.count']['before'][0]['quote'] == 'A: Count = 40'
    assert report['changes']['lines']['1:2'] == [None, ['new hash', 'pending']]
    rows = {r['question']: r for r in report['questions']}
    assert rows['a.pass_']['after_candidate_path'] == [
        'fact:a.count', 'prop:count', 'law:policy/Double', 'prop:score', 'law:policy/Pass', 'prop:pass_', 'ask:a.pass_']
    assert rows['a.pass_']['status'] == 'not_run' and not rows['a.other']['after_candidate_path']
    assert rows['a.score']['status'] == 'added' and rows['a.count']['status'] == 'removed'


def test_citation_only_and_removed_rule_remain_visible(tmp_path):
    a, b = tmp_path / 'a', tmp_path / 'b'
    bundle(a)
    right = bundle(b, quote='Same count: 40')
    del right['rules']['policy/Pass']
    save(b, right)
    r = impact.compare(a, b, None)
    assert r['changes']['facts']['a.count']['kind'] == 'citation'
    assert r['changes']['rules']['policy/Pass']['after'] is None
    q = next(row for row in r['questions'] if row['question'] == 'a.pass_')
    assert 'law:policy/Pass' in q['before_candidate_path'] and q['after_candidate_path'] is None


@pytest.mark.parametrize('mismatch', ['namespace', 'doc', 'module'])
def test_builds_must_belong_together(tmp_path, mismatch):
    a, b = tmp_path / 'a', tmp_path / 'b'
    bundle(a)
    right = bundle(b)
    right['identity'][mismatch] = 'other'
    if mismatch == 'module':
        (b / 'other.k').write_text('module other\n', encoding='utf-8')
        right['files']['other.k'] = impact.digest((b / 'other.k').read_bytes())
    save(b, right)
    with pytest.raises(ValueError, match='same document ID'):
        impact.compare(a, b, None)


@pytest.mark.parametrize('name', ['draft.k', 'policy.k', 'impact.json'])
def test_changed_files_block_preview_and_replay(tmp_path, name):
    bundle(tmp_path / 'a')
    (tmp_path / 'a' / name).write_bytes(b'changed')
    with pytest.raises(ValueError, match='Changed'):
        impact.compare(tmp_path / 'a', tmp_path / 'a', Path('not-called'))


def test_missing_import_fails_without_using_global_library(tmp_path):
    out = tmp_path / 'frozen'
    out.mkdir()
    (tmp_path / 'policy.k').write_text('module policy\nimport physics.ohm\n', encoding='utf-8')
    with pytest.raises(ValueError, match='supply all'):
        impact.freeze_modules(out, 'policy', tmp_path)


def test_replay_all_even_without_static_path_and_no_cross_version_fact_ids(tmp_path, monkeypatch):
    a, b = tmp_path / 'a', tmp_path / 'b'
    bundle(a)
    right = bundle(b, value='55', quote='A: Count = 55')
    right['premises'] = {'draft/Review/g2': 'a.count'}
    save(b, right)
    calls = []

    def invoke(exe, cwd, *args, trust):
        calls.append((cwd.name, trust, args))
        assert '-q' not in args and '--db' not in args and cwd not in (a, b)
        before = cwd.name == 'before'
        return '\n'.join(json.dumps(dict(scenario='draft/Review', target=q, execution='completed', logical='proven',
                                        value=dict(value=2 if before or q != 'a.other' else 3),
                                        used_premises=['draft/Review/g1' if before else 'draft/Review/g2']))
                         for q in right['questions'])

    monkeypatch.setattr(impact, 'invoke', invoke)
    rows = {r['question']: r for r in impact.compare(a, b, Path('kf'))['questions']}
    assert [(n, ok) for n, ok, _ in calls] == [('before', True), ('after', True)]
    assert rows['a.other']['status'] == 'changed' and rows['a.other']['after_candidate_path'] is None
    assert rows['a.count']['status'] == 'unchanged' and not rows['a.count']['premise_set_changed']
    assert rows['a.count']['before']['used_changed_facts'] == ['a.count']
    assert rows['a.count']['after']['used_facts'] == {'draft/Review/g2': 'a.count'}


@pytest.mark.parametrize('state,logical,status', [('timeout', None, 'inconclusive'),
                                                  ('completed', 'undetermined', 'same_status'),
                                                  ('completed', 'undefined', 'same_status')])
def test_unknown_is_not_a_confirmed_unchanged_answer(state, logical, status):
    record = dict(execution=state, logical=logical, value=None)
    assert impact.outcome(record, record) == status


@pytest.mark.skipif(not os.environ.get('FREEHAND_TEST_KF'), reason='set FREEHAND_TEST_KF to a local executable')
def test_real_transitive_import_changes_without_source_change(tmp_path, capsys):
    kf = os.environ['FREEHAND_TEST_KF']
    source = tmp_path / 'input.txt'
    source.write_bytes(b'Item A: Count = 2\n')
    modules = tmp_path / 'modules'
    modules.mkdir()
    (modules / 'policy.k').write_bytes(b'module policy\nimport base\n')
    plan = tmp_path / 'plan.json'
    write(plan, dict(module='policy', doc='sample', namespace='default', sha256=impact.digest(source.read_bytes()),
                     entities=[dict(type='Item', label='Item A', id='a')],
                     concepts=[dict(type='Item', label='Count', id='count', property='n')]))
    for name, constant in [('a', 1), ('b', 2)]:
        (modules / 'base.k').write_text(f'module base\nconcept Item\n  has n: Int fixed\n  has score: Int fixed\n'
                                        f'law Score\n  for every x: Item\n  states x.score = {constant} * x.n\n',
                                        encoding='utf-8')
        rc = cli.main(['knowledge', '--db', str(tmp_path / 'absent'), 'compile', str(source), '--doc', 'sample',
                       '--module', 'policy', '--module-path', str(modules), '--out', str(tmp_path / name),
                       '--freeze', '--ask', 'a.score', '--plan', str(plan), '--kf', kf])
        out, err = capsys.readouterr()
        assert rc == 0 and json.loads(out)['validation'] == 'checked', (out, err)
    (modules / 'base.k').unlink()
    source.unlink()
    assert cli.main(['impact', str(tmp_path / 'a'), str(tmp_path / 'b'), '--kf', kf, '--replay-reviewed']) == 0
    r = json.loads(capsys.readouterr().out)
    assert r['before'] == r['after'] and not r['changes']['facts'] and not r['changes']['lines']
    assert list(r['changes']['modules']) == ['base.k'] and list(r['changes']['rules']) == ['base/Score']
    q, = r['questions']
    assert q['status'] == 'changed' and q['before']['value']['value'] == '2' and q['after']['value']['value'] == '4'
    assert q['after']['used_changed_rules'] == ['base/Score'] and not (tmp_path / 'absent').exists()
