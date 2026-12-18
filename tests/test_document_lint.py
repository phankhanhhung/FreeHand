"""Semantic findings are source witnesses for a reviewer, not automatic replacements."""
import json

import pytest

from freehand import cli, document_lint, document_semantics
from test_document_structure import outline


def findings(text):
    blocks = list(outline(text).values())
    document_semantics.annotate(blocks)
    return document_lint.inspect(blocks)


@pytest.mark.parametrize('left,right,kind', [('<', '>', 'threshold_gap'), ('<=', '>=', 'threshold_conflict'),
                                             ('≤', '≥', 'threshold_conflict'), ('<', '>=', None),
                                             ('<=', '>', None)])
def test_missing_or_conflicting_equality_case(left, right, kind):
    result = findings(f'Nếu Điểm {left} 50 thì Đạt = false.\nNếu Điểm {right} 50.0 thì Đạt = true.')
    if not kind:
        assert result == []
        return
    item, = result
    assert item['code'] == kind and item['witness'] == {'Điểm': '50'}
    assert item['blocks'] == ['1:1','1:2'] and item['property'] == 'Đạt'


@pytest.mark.parametrize('addition', ['If Score = 10 then Pass = false.', 'If Score > 8 then Pass = true.'])
def test_other_coverage_at_the_same_boundary_is_respected(addition):
    rules = 'If Score < 10 then Pass = false.\nIf Score > 10 then Pass = true.\n'
    assert findings(rules+addition) == []


def test_grouping_never_mixes_properties_sections_quotes_and_email_conditions():
    assert not findings('If Speed < 5 then A = false.\nIf Speed > 5 then B = true.\n'
                        'Điều 3. Cước\nIf Speed > 5 then A = true.\n> If Speed < 5 then A = false.\n'
                        '=== Thư 4 ===\n\nIf Speed < 5 then A = false.\nIf Speed > 5 then A = true.')


def test_ref_and_calendar_findings_point_to_evidence():
    result = findings('Điều 1. Quy tắc\n1.1. Bên A phải thông báo trong vòng 3 ngày theo khoản 9.2.')
    assert {f['code'] for f in result} >= {'missing_reference','calendar_definition','trigger'}
    assert all(f['blocks']==['1:2'] for f in result)


def test_closed_definition_cycle_and_direct_self_reference():
    result = findings('Phí nghĩa là Giá.\nGiá nghĩa là Tổng.\nTổng nghĩa là Phí.\nA nghĩa là A.\nB nghĩa là A.')
    assert [f['blocks'] for f in result if f['code']=='definition_cycle']==[['1:1','1:2','1:3'],['1:4']]
    assert not findings('A nghĩa là B.\nA nghĩa là C.\nB nghĩa là A.')


def test_lint_cli_filters_after_resolving_and_rejects_partial_rule_source(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path/'home'))
    src, ir = tmp_path/'policy.txt', tmp_path/'policy.json'
    src.write_text('A nghĩa là A.\nIf Count < 4 then Ok = false.\nIf Count > 4 then Ok = true.',encoding='utf-8')
    base = [str(src),'--doc','policy']
    assert cli.main(['document','extract',*base,'--out',str(ir)]) == 0
    capsys.readouterr()
    cmd = ['document','audit',*base,'--ir',str(ir)]
    assert cli.main([*cmd,'--line','1:3']) == 0
    report = json.loads(capsys.readouterr().out)
    assert not report['published'] and len(report['findings']) == 1
    assert report['findings'][0]['blocks']==['1:2','1:3']
    assert cli.main([*cmd,'--rules',str(src)]) == 1
    assert 'together' in capsys.readouterr().err
    out = tmp_path/'findings.json'
    assert cli.main([*cmd,'--out',str(out)]) == 0
    assert len(json.loads(out.read_text(encoding='utf-8'))['findings']) == 2
    src.write_text('Other text',encoding='utf-8')
    assert cli.main(cmd) == 1
    assert 'SHA-256' in capsys.readouterr().err
