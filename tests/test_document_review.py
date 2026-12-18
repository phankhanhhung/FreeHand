"""A correspondence screen compares observed attributes, never declares an agreement effective."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from freehand import cli


RULES = ('Điều 1. Thẩm quyền\n1.1. Đại diện Bên A: bà Hà Lan.\n1.2. Đại diện Bên B: ông Lê Bảo.\n'
         '1.3. Chỉ Đại diện Bên A và Đại diện Bên B có thẩm quyền thống nhất đơn giá.\n'
         '1.4. Thư điện tử từ tên miền @lan.test, @bao.test là văn bản giao dịch.')
MAIL = ('=== Thư 1 ===\nTừ: Hà Lan <a@lan.test>\nĐến: B\nNgày giờ: 12/04/2025 15:30\nTiêu đề: Điều chỉnh\n'
        'Message-ID: <one>\n\nĐề nghị đơn giá 420.000 đồng/m3 cho 135 m3 đoạn Km1+010–Km1+145.\n'
        '=== Thư 2 ===\nTừ: Lê Bảo <b@bao.test>\nĐến: A\nNgày giờ: 13/04/2025 08:30\nTiêu đề: Re: Điều chỉnh\n'
        'In-Reply-To: <one>\n\nĐồng ý đơn giá 420.000 đồng/m3 cho 135 m3 đoạn Km1+010–Km1+145.')


@pytest.fixture
def run(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path/'home'))

    def call(*argv, error=None):
        rc = cli.main(['document', *map(str, argv)])
        out, err = capsys.readouterr()
        if error:
            assert rc == 1 and error in err and not out, (out, err)
            return
        assert rc == 0 and not err, (out, err)
        return json.loads(out)

    def process(rules=RULES, chain=MAIL, extra=(), error=None):
        for doc, text in [('mail', chain), ('terms', rules)]:
            (tmp_path/doc).write_text(text, encoding='utf-8')
            call('extract', tmp_path/doc, '--doc', doc, '--out', tmp_path/(doc+'.json'))
        return call('audit', tmp_path/'mail', '--doc', 'mail', '--ir', tmp_path/'mail.json',
                    '--rules', tmp_path/'terms', '--rules-doc', 'terms', '--rules-ir', tmp_path/'terms.json',
                    *extra, error=error)
    return process


def screen(report):
    act, = report['approvals']
    request, = act['possible_proposals']
    assert request['validity'] == act['validity'] == 'undetermined'
    return request['price_review']


def test_exact_pair_is_not_a_validity_finding(run):
    review = screen(run())
    assert review['issues'] == []
    assert review['request']['prices'] == [{'raw': '420.000', 'unit': 'm3'}]
    assert review['reply']['quantities'] == [{'raw': '135', 'unit': 'm3'}]
    assert review['reply']['segments'] == ['km1+010–km1+145']
    assert all(v is True for v in review['observations'].values())


@pytest.mark.parametrize('old,new,issue', [
    ('Đề nghị đơn giá 420.000 đồng/m3', 'Đề nghị xem xét đơn giá', 'request_price_missing'),
    ('Đồng ý đơn giá 420.000', 'Đồng ý đơn giá 421.000', 'price_tokens_differ'),
    ('Đồng ý đơn giá 420.000 đồng/m3', 'Đồng ý đơn giá 420.000 đồng/m2', 'price_units_differ'),
    ('Đề nghị đơn giá', 'Đề nghị đơn giá 220.000 đồng/m3 hoặc', 'request_price_ambiguous'),
    ('Đề nghị đơn giá 420.000', 'Đề nghị đơn giá −420.000', 'request_price_missing'),
    ('cho 135 m3', 'cho 125 m3', 'quantity_tokens_differ'),
    ('Km1+145', 'Km1+150', 'segments_differ'),
    ('In-Reply-To: <one>\n', '', 'subject_only'),
    ('13/04/2025', '11/04/2025', 'reply_not_later'),
    ('b@bao.test', 'b@extra.bao.test', 'domain_not_listed'),
    ('Lê Bảo <', 'Nguyễn Hải <', 'not_named_counterparties'),
    ('Lê Bảo <b@bao.test>', 'Hà Lan <a@lan.test>', 'not_named_counterparties'),
])
def test_pair_disagreements_are_evidence_issues_not_rulings(run, old, new, issue):
    result = screen(run(chain=MAIL.replace(old, new, 1)))
    assert issue in result['issues']
    assert any(v is not True for v in result['observations'].values())


@pytest.mark.parametrize('sender,issue', [('Hà Lan <c@lan.test>', 'multiple_mailboxes'),
                                          ('Khác <b@bao.test>', 'shared_mailbox')])
def test_mailbox_collisions_use_full_context_even_when_a_single_line_is_selected(run, sender, issue):
    other = f'\n=== Thư 3 ===\nTừ: {sender}\nĐến: X\nTiêu đề: Thư ngoài\nNgày giờ: 14/04/2025 12:00\n\nOK.'
    review = screen(run(chain=MAIL+other, extra=['--line', '1:16']))
    assert issue in review['issues'] and review['observations']['uniqueHeaderPairs'] is False
    assert '1:17' in review['collisions']


GRANT = 'Ông Lê Bảo được ủy quyền duyệt đơn giá từ 01/01/2025 đến 30/06/2025.'


@pytest.mark.parametrize('day,expected', [('12/04/2025', 'before_message'), ('13/04/2025', 'same_day'),
                                          ('15/04/2025', 'after_message'), ('10/12/2024', 'before_grant'),
                                          ('31/02/2025', 'uncertain')])
def test_revocation_scope_and_timing(run, day, expected):
    rule = GRANT + f'\nThu hồi ủy quyền duyệt đơn giá của ông Lê Bảo từ ngày {day}.'
    report = run(rule)
    item = report['approvals'][0]
    grant, = item['checks'][0]['grants']
    assert grant['revocations'] == [dict(evidence='1:2#1', timing=expected)]
    assert item['validity'] == 'undetermined'
    assert ('revocation_before_message' in item['checks'][0]['flags']) == (expected == 'before_message')


@pytest.mark.parametrize('who,action', [('Lê Bảo','khối lượng'),('Lê Nam','đơn giá')])
def test_revocations_for_another_person_or_scope_are_not_applied(run, who, action):
    report = run(GRANT+f'\nThu hồi ủy quyền duyệt {action} của ông {who} từ 01/03/2025.')
    grant, = report['approvals'][0]['checks'][0]['grants']
    assert not grant['revocations']


def test_both_messages_have_same_incompatible_unit(run):
    review = screen(run(chain=MAIL.replace('đồng/m3', 'đồng/m2')))
    assert review['observations']['samePriceToken'] is True
    assert review['observations']['compatibleUnits'] is False and 'incompatible_units' in review['issues']


@pytest.mark.parametrize('change', ['proposal', 'multiple', 'unlinked', 'quote', 'none'])
def test_do_not_project_unsupported_price_situations(run, tmp_path, monkeypatch, change):
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: pytest.fail('Cannot invoke kf here'))
    msg = MAIL
    args = ['--k-out', tmp_path/'draft']
    if change != 'none':
        args += ['--line', '1:8' if change == 'proposal' else '1:16']
    error = 'single price approval'
    if change == 'multiple':
        msg = msg.replace('=== Thư 2', 'Đề nghị đơn giá 21 đồng/m3.\n=== Thư 2')
        args[-1] = '1:17'
        error = 'single related'
    if change == 'unlinked':
        msg = msg.replace('In-Reply-To: <one>', 'In-Reply-To: <two>')
        error = 'single related'
    if change == 'quote':
        msg = msg.replace('Đề nghị đơn giá', 'Đề nghị “đơn giá”')
        error = 'Unsupported quote'
    run(chain=msg, extra=args, error=error)
    assert not (tmp_path/'draft').exists()


@pytest.fixture
def kf_calls(monkeypatch):
    calls = []

    def invoke(argv, *, cwd, **kwargs):
        assert '--trust' not in argv and '--db' not in argv
        step = next(x for x in ['quotes', 'fill', 'check', 'verify'] if x in argv)
        calls.append(step)
        text = ''
        if step == 'quotes':
            assert argv.count('--source') == 2
            lines = (cwd/'draft.form').read_text(encoding='utf-8').splitlines()
            text = json.dumps([{'status': 'judgment', 'path': l.split(' ')[0]} for l in lines if l.startswith('pair.')])
        elif step == 'fill':
            (cwd/'draft.k').write_text('module draft\nimport screening\n', encoding='utf-8')
        elif step == 'verify':
            text = '{"verified":true}'
        return subprocess.CompletedProcess(argv, 0, text, '')
    monkeypatch.setattr(subprocess, 'run', invoke)
    return calls


def test_known_observations_become_quoted_judgments_only(run, tmp_path, kf_calls):
    out = tmp_path/'review'
    msg = MAIL.replace('Đề nghị đơn giá 420.000 đồng/m3', 'Đề nghị xem xét đơn giá')
    r = run(chain=msg, extra=['--line', '1:16', '--k-out', out])
    assert kf_calls == ['quotes', 'fill', 'check', 'verify']
    assert not r['published'] and r['validity'] == 'undetermined' and r['verified']
    report = json.loads((out/'report.json').read_text(encoding='utf-8'))
    assert {ref['doc'] for ref in report['evidence']['namedPair']} == {'mail', 'terms'}
    assert {ref['id'] for ref in report['evidence']['priceInBoth']} == {'1:8#1', '1:16#1'}
    assert 'samePriceToken' not in report['evidence']
    form = (out/'draft.form').read_text(encoding='utf-8')
    assert 'pair.priceInBoth = false' in form and 'pair.samePriceToken =' not in form
    assert not list(out.glob('*.txt'))


@pytest.mark.parametrize('bad_step', ['quotes', 'fill', 'check', 'verify'])
def test_transaction_does_not_leave_draft_on_kf_failure(run, tmp_path, kf_calls, monkeypatch, bad_step):
    ok = subprocess.run

    def fail(argv, **opts):
        if bad_step in argv:
            return subprocess.CompletedProcess(argv, 1, '', 'bad')
        return ok(argv, **opts)
    monkeypatch.setattr(subprocess, 'run', fail)
    out = tmp_path/'error'
    run(extra=['--line', '1:16', '--k-out', out], error='failed')
    assert not out.exists()


@pytest.mark.skipif(not os.environ.get('FREEHAND_TEST_KF'), reason='needs kf')
@pytest.mark.parametrize('offer,compare,result', [
    ('420.000 đồng/m3','[proven] pair.samePriceToken = true', 'true'),
    ('415.000 đồng/m3','[proven] pair.samePriceToken = false', 'false'),
    ('','[undetermined] pair.samePriceToken', 'false'),
])
def test_kf_price_pair_missing_is_not_mismatch(run, tmp_path, offer, compare, result):
    out = tmp_path/'real'
    exe = str(Path(os.environ['FREEHAND_TEST_KF']).absolute())
    r = run(chain=MAIL.replace('420.000 đồng/m3', offer, 1), extra=['--line','1:16','--k-out',out,'--kf',exe])
    assert r['verified'] and r['validity'] == 'undetermined'
    # Only the synthetic examples in this test are trusted, never a CLI user's input.
    proc = subprocess.run([exe, '--path', str(out), '--trust', 'ask', 'draft.k', '-s', 'Review'], cwd=out,
                          encoding='utf-8', capture_output=True, timeout=60, check=True)
    assert compare in proc.stdout and f'[proven] pair.directMatch = {result}' in proc.stdout


@pytest.mark.parametrize('prefix', ['Chưa đồng ý', 'Từ chối', 'Đồng ý nếu được ký', 'Sẽ đồng ý',
                                    'Thu hồi thư đồng ý', 'Đã đồng ý nhưng phải có biên bản', '> Đồng ý'])
def test_denial_future_qualified_acts_and_quotes_cannot_create_a_direct_screen(run, prefix):
    assert not run(chain=MAIL.replace('Đồng ý', prefix))['approvals']


def test_source_mismatch_and_existing_output_are_rejected_before_kf(run, monkeypatch, tmp_path):
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kw: pytest.fail('kf should not run'))
    out = tmp_path/'existing'
    out.mkdir()
    run(extra=['--line', '1:16', '--k-out', out], error='new K output')
    assert not list(out.iterdir())


@pytest.mark.parametrize('step,result', [('quotes', '[]'), ('verify', '{"verified":false}')])
def test_missing_quote_results_or_failed_verification_never_make_a_draft(run, kf_calls, tmp_path,
                                                                         monkeypatch, step, result):
    ok = subprocess.run

    def fail(argv, **opts):
        if step in argv:
            return subprocess.CompletedProcess(argv, 0, result, '')
        return ok(argv, **opts)
    monkeypatch.setattr(subprocess, 'run', fail)
    out = tmp_path/'not-created'
    run(extra=['--line', '1:16', '--k-out', out], error='judgment' if step == 'quotes' else 'invariant')
    assert not out.exists()
