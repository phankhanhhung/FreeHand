"""No extractor output crosses a review boundary. Validate by replay, not trust in embedded metadata."""
from __future__ import annotations

import json
import os
import stat

import pytest

from freehand import cli, document_ir, document_semantics
from test_document_structure import outline
from test_efficiency import tiny_pdf


@pytest.fixture
def document(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path / 'home'))

    def run(*args, error=''):
        status = cli.main(['document', *map(str, args)])
        out, err = capsys.readouterr()
        if error:
            assert status == 1 and error in err and not out, (args, out, err)
            return
        assert status == 0 and not err, (args, out, err)
        return json.loads(out)
    return run


MAIL = ('=== Thư 7 ===\nTừ: Lê Nam <nam@example.test>\nĐến: Mai\nNgày giờ: 04/05/2025 08:30\n'
        'Tiêu đề: Tổ đội số 1\n\n')


def annotated(text):
    blocks = list(outline(text).values())
    document_semantics.annotate(blocks)
    return blocks


def kinds(block):
    return [c['kind'] for c in block.get('candidates', [])]


def test_notification_keeps_unknown_calendar_until_review():
    data = annotated('Điều 3. Thời hạn\n3.1. Nhà thầu phải thông báo cho chủ đầu tư trong vòng 7 ngày '
                     'kể từ khi phát hiện sự kiện.')
    record, = data[-1]['candidates']
    assert record['subject'] == 'Nhà thầu' and record['recipient'] == 'chủ đầu tư'
    assert record['status'] == 'proposed' and record['action'] == 'notify'
    assert record['deadline'] == dict(value=7, unit='day', calendar='unknown', bound='maximum',
                                      trigger='phát hiện sự kiện')
    assert 'calendar_definition' in record['missing']
    assert document_semantics.deadline('Không dưới 7 ngày làm việc') == dict(
        value=7, unit='day', calendar='business', bound='minimum')


@pytest.mark.parametrize('text,expected', [
    ('- Phía phải tuyến: rào quanh hố móng.', []),
    ('Km1+500 bên phải, lề phải đường.', []),
    ('Phía phải tuyến phải bố trí đèn.', ['obligation']),
    ('Sửa tiêu chí mơ hồ và đo lại độ nhất trí.', []),
    ('Đề nghị sửa lại mép lớp đá bị bong.', ['proposal']),
    ('5. Kiến nghị, đề xuất:', []),
    ('Chỉ chấp thuận khi có chữ ký.', ['rule']),
    ('Chưa đồng ý đơn giá này.', ['denial']),
    ('Không được thi công khi chưa phê duyệt.', ['prohibition']),
    ('Đề nghị chấp thuận đơn giá 500.000 đồng.', ['proposal']),
    ('Đã đồng ý điều chỉnh đơn giá.', ['approval']),
    ('Báo cáo khối lượng ước, chưa nghiệm thu: 75 m3.', ['estimate']),
    ('Nhà thầu cho rằng chủ đầu tư đã đồng ý.', ['claim']),
    ('Đính chính số liệu đã phê duyệt từ 15 thành 12.', ['correction']),
    ('Thu hồi văn bản đồng ý hôm trước.', ['revocation']),
    ('> Ban đồng ý đơn giá này.', []),
    ('Kết luận: Đồng ý nghiệm thu khối lượng trên.', ['claim']),
    ('Ban đồng ý chứ?', ['claim']),
])
def test_speech_acts_are_not_facts_or_lexical_false_positives(text, expected):
    message, block = annotated(MAIL + text)
    assert kinds(block) == expected
    assert all(c['message'] == message['id'] and c['status'] == 'proposed' for c in block.get('candidates', []))


def test_representation_distinct_from_identity_and_contradicted_role():
    b = annotated('Ông Nam đại diện Công ty Đông.\nCông ty Đông không phải Bên A.')
    assert [r['candidates'][0]['relation'] for r in b] == ['represents', 'different_from']


def test_report_copied_in_body_is_not_a_message_from_sender():
    blocks = annotated(MAIL + '----- Original Message -----\nFrom: Bảo\nBan đồng ý điều chỉnh đơn giá.')
    assert all(b['kind'] == 'quotation' and 'candidates' not in b for b in blocks[1:])


def test_command_replays_exact_snapshot_and_returns_source_context(document, tmp_path):
    src, ir = tmp_path / 'mail.txt', tmp_path / 'ir.json'
    src.write_text(MAIL + 'Gửi Ban,\nCông ty đề nghị tăng\nđơn giá 520.000 đồng/m3.', encoding='utf-8')
    args = [src, '--doc', 'chain', '--namespace', 'case']
    built = document('extract', *args, '--out', ir)
    assert not built['published'] and built['summary']['nonblank_lines'] == 8
    if os.name != 'nt':
        assert stat.S_IMODE(ir.stat().st_mode) & 0o077 == 0
    row = document('validate', *args, '--ir', ir, '--line', '1:9')
    assert row['reproduced'] and row['ir_sha256'] == built['ir_sha256']
    assert row['block']['id'] == '1:8' and row['ancestors'][0]['headers']['name'] == 'Lê Nam'
    assert row['block']['measurements'] == [{'raw': '520.000', 'unit': 'đồng/m3'}]
    assert kinds(row['block']) == ['proposal']
    document('validate', *args, '--ir', ir, '--line', '1:6', error='nonblank')
    document('validate', src, '--doc', 'chain', '--ir', ir, error='namespace')
    document('validate', src, '--namespace', 'case', '--doc', 'other', '--ir', ir, error='doc ID')
    document('extract', *args, '--out', ir, error='exist')
    src.write_text('A different source', encoding='utf-8')
    document('validate', *args, '--ir', ir, error='SHA-256')


def test_pdf_and_empty_source_pin_digest_and_preserve_blank_pages(document, tmp_path):
    for name, content, blank in [('manual.pdf', tiny_pdf(), []), ('empty.txt', b' \n', [1])]:
        src, out = tmp_path/name, tmp_path/(name+'.json')
        src.write_bytes(content)
        r = document('extract', src, '--doc', 'd', '--out', out)
        assert r['summary']['blank_pages'] == blank and r['summary']['pages'] == 1
        assert document('validate', src, '--doc', 'd', '--ir', out)['reproduced']


@pytest.mark.parametrize('field', ['span', 'type', 'omission', 'invented', 'role', 'status', 'format', 'duplicate'])
def test_validation_cannot_be_bypassed_by_rehashing_damaged_ir(document, tmp_path, field):
    src, ir = tmp_path/'doc.txt', tmp_path/'ir.json'
    src.write_text(MAIL + 'Đề nghị ký biên bản.', encoding='utf-8')
    document('extract', src, '--doc', 'a', '--out', ir)
    data = json.loads(ir.read_text(encoding='utf-8'))
    if field == 'span':
        data['blocks'][1]['spans'][0]['start'] = 5
    elif field == 'type':
        data['summary']['pages'] = True
    elif field == 'omission':
        data['blocks'].pop()
    elif field == 'invented':
        data['raw_k'] = 'not source data'
    elif field == 'role':
        data['blocks'][0]['headers']['name'] = 'Director'
    elif field == 'status':
        data['blocks'][1]['candidates'][0]['status'] = 'accepted'
    elif field == 'format':
        data['extractor'] = 0
    raw = document_ir.encode(data)
    if field == 'duplicate':
        raw = '{"doc":"other",' + raw[1:]
    ir.write_text(raw, encoding='utf-8')
    document('validate', src, '--doc', 'a', '--ir', ir, error='Duplicate' if field == 'duplicate' else 'D-IR')


def test_independent_statement_fragments_carry_their_own_quote_and_deadline():
    body = 'Đề nghị huy động trong 5 ngày; tuyến vẫn phải thông xe.'
    b = annotated(MAIL + body)[1]
    assert kinds(b) == ['proposal', 'obligation']
    assert [c['quote'] for c in b['candidates']] == [part.strip() for part in body.split(';')]
    assert 'deadline' not in b['candidates'][1]
    assert kinds(annotated(MAIL + 'Đề nghị huy động; nếu phải thông báo, gửi bản sao.')[1]) == ['proposal']


def test_minutes_or_log_do_not_attribute_approval_to_person_sending_the_record():
    for name in ('Biên bản họp', 'Nhật ký ngày 4'):
        body = 'Ban chấp thuận khối lượng phát sinh theo đề nghị của Nhà thầu.'
        block = annotated(MAIL.replace('Tổ đội số 1', name) + body)[1]
        claim, = block['candidates']
        assert claim['kind'] == 'claim' and claim['speech_act'] == 'approval'
        assert 'signed_record' in claim['missing'] and claim['actions'] == ['quantity']


@pytest.fixture
def audit_pair(document, tmp_path):
    def prepare(rules, chain=MAIL + 'Ban đồng ý điều chỉnh đơn giá.'):
        contract, source = tmp_path/'contract', tmp_path/'mail'
        left, right = tmp_path/'contract.json', tmp_path/'mail.json'
        contract.write_text(rules, encoding='utf-8')
        source.write_text(chain, encoding='utf-8')
        document('extract', contract, '--doc', 'contract', '--out', left)
        document('extract', source, '--doc', 'mail', '--out', right)
        return ['audit', source, '--doc', 'mail', '--ir', right,
                '--rules', contract, '--rules-doc', 'contract', '--rules-ir', left]
    return prepare


RULES = ('Điều 2. Thẩm quyền\n2.1. Đại diện Bên A: bà Hà Lan.\n2.2. Đại diện Bên B: ông Lê Bảo.\n'
         '2.3. Chỉ Đại diện Bên A và Đại diện Bên B có thẩm quyền thống nhất đơn giá.')


def test_compare_exclusive_scope_and_reply_hint_not_authority(document, audit_pair):
    req = MAIL.replace('Thư 7', 'Thư 6') + 'Đề nghị tăng đơn giá.\n\n'
    reply = MAIL.replace('Tiêu đề: ', 'Tiêu đề: Re: ') + 'Ban đồng ý điều chỉnh đơn giá.'
    args = audit_pair(RULES, req + reply)
    audit = document(*args)
    approval, = audit['approvals']
    assert approval['validity'] == 'undetermined'
    assert approval['possible_proposals'][0]['evidence'] == '1:7#1'
    assert approval['reply_hint']['via'] == 'subject_only'
    assert approval['checks'][0]['flags'] == ['outside_named_roles']
    assert approval['checks'][0]['rules'][0]['evidence'] == '1:4#1'
    assert not audit['published'] and audit['rules']['doc'] == 'contract'
    selected = document(*args, '--line', '1:7')
    assert not selected['approvals'] and selected['selected']['candidates'][0]['kind'] == 'proposal'


@pytest.mark.parametrize('window,timing', [('từ 05/05/2025 đến 09/05/2025', 'not_started'),
                                           ('từ 01/03/2025 đến 04/04/2025', 'expired'),
                                           ('từ 02/05/2025 đến 10/05/2025', 'inside_dates'),
                                           ('từ 04/05/2025 đến 10/05/2025', 'boundary_date'),
                                           ('từ ngày 31/02/2025', 'open_or_missing_dates'),
                                           ('từ 12/03/2025 đến 01/03/2025', 'open_or_missing_dates')])
def test_grants_keep_scope_and_dates_separate_from_validity(document, audit_pair, window, timing):
    text = ('Ông Lê Nam được ủy quyền duyệt khối lượng từ 01/01/2025 đến 31/12/2025.\n'
            f'Ông Lê Nam được ủy quyền duyệt đơn giá {window}.')
    result = document(*audit_pair(text))['approvals'][0]
    check, = result['checks']
    assert result['validity'] == 'undetermined'
    assert 'scope_mismatch' in check['flags']
    assert check['grants'][0]['scope_match'] is False
    assert check['grants'][1]['scope_match'] is True and check['grants'][1]['timing'] == timing


def test_different_actor_same_display_name_still_requires_review(document, audit_pair):
    args = audit_pair(RULES.replace('Lê Bảo', 'Lê Nam') + '\nThu hồi văn bản ủy quyền cũ.')
    approval, = document(*args)['approvals']
    assert approval['checks'][0]['flags'] == ['review_corrections']
    assert 'sender_identity' in approval['missing'] and approval['validity'] == 'undetermined'


def test_recheck_both_ir_documents_before_any_output(document, tmp_path, audit_pair):
    args = audit_pair(RULES)
    contract = tmp_path/'contract'
    contract.write_text(RULES + ' More.', encoding='utf-8')
    report = tmp_path/'report'
    document(*args, '--out', report, error='SHA-256')
    assert not report.exists()
    contract.write_text(RULES, encoding='utf-8')
    assert document(*args, '--out', report)['approvals'] == 1
    document(*args, '--out', report, error='exist')


def test_both_senders_are_screened_and_conditional_clauses_remain_open(document, audit_pair):
    rules = (RULES + '\n2.4. Thỏa thuận về đơn giá chỉ có hiệu lực khi Giám đốc chấp thuận.\n'
             '2.5. Khối lượng chỉ có hiệu lực khi có nghiệm thu.')
    msg = MAIL.replace('Thư 7', 'Thư 6').replace('Lê Nam', 'Hà Lan').replace('08:30', '08:00')
    reply = MAIL.replace('Tiêu đề: ', 'Tiêu đề: Re: ') + 'Ban đồng ý điều chỉnh đơn giá.'
    result = document(*audit_pair(rules, msg + 'Đề nghị tăng đơn giá.\n' + reply))
    act, = result['approvals']
    other, = act['possible_proposals']
    assert other['evidence'] == '1:7#1' and other['message'] == '6' and other['sender'] == 'Hà Lan'
    assert other['earlier'] is True and other['checks'][0]['flags'] == []
    assert act['checks'][0]['flags'] == ['outside_named_roles']
    assert act['checks'][0]['review_rules'] == [{'evidence': '1:5#1', 'clause': '2.4'}]
    assert other['validity'] == act['validity'] == 'undetermined'


def test_irreconcilable_dates_do_not_establish_agreement(document, audit_pair):
    request = MAIL.replace('Thư 7', 'Thư 6').replace('08:30', '09:00') + 'Đề nghị tăng đơn giá.\n'
    response = MAIL.replace('Tiêu đề: ', 'Tiêu đề: Re: ') + 'Ban đồng ý điều chỉnh đơn giá.'
    result = document(*audit_pair(RULES, request + response))
    act, = result['approvals']
    assert act['possible_proposals'][0]['earlier'] is False and act['validity'] == 'undetermined'


def test_ambiguous_holders_do_not_prove_sender_is_outside_roles(document, audit_pair):
    act, = document(*audit_pair(RULES.replace('Bên A: bà Hà Lan', 'Bên B: bà Hà Lan')))['approvals']
    assert act['checks'][0]['flags'] == ['ambiguous_holder', 'missing_holder']


@pytest.mark.parametrize('body,kind', [
    ('Các bên phải thông báo trong 2 ngày.', 'obligation'),
    ('Hai bên phải chấp thuận bằng văn bản.', 'obligation'),
    ('Đại diện được quyền phê duyệt đơn giá.', 'permission'),
    ('Chủ đầu tư được khấu trừ khi có báo cáo.', 'rule'),
    ('Nếu Hội đồng đồng ý thì sẽ thông báo.', 'rule'),
])
def test_scope_of_modal_and_direction_words(body, kind):
    row = annotated('Điều 2. Bảo đảm\n2.1. ' + body)[1]
    assert kinds(row) == [kind]


def test_quoted_or_reported_agreement_in_reply_to_minutes_is_not_personal_assent():
    for subject in ['Re: NHẬT KÝ thi công', 'FW: Họp', 'Trả lời: Biên bản số 7']:
        row = annotated(MAIL.replace('Tổ đội số 1', subject) + 'Đồng ý thi công.')[1]
        assert kinds(row) == ['claim']


CHANNEL = 'Thư điện tử từ tên miền @example.test (Bên A), @other.test (Bên B) là văn bản giao dịch.'


@pytest.mark.parametrize('domain,match', [('Example.Test', True), ('other.test', True),
                                          ('notexample.test', False), ('example.test.com', False)])
def test_channel_is_an_exact_address_hint_not_proof(document, audit_pair, domain, match):
    msg = MAIL.replace('example.test', domain) + 'Đồng ý đơn giá.'
    act, = document(*audit_pair(CHANNEL, msg))['approvals']
    assert act['channel'] == dict(evidence='1:1#1', domain=domain.lower(), listed=match)
    assert act['validity'] == 'undetermined' and 'sender_identity' in act['missing']


@pytest.mark.parametrize('policy', [CHANNEL.replace(' là văn', ' không là văn'), CHANNEL + '\n' + CHANNEL,
                                    CHANNEL.replace('@other.test', 'không gồm @other.test'),
                                    'Dự thảo: ' + CHANNEL])
def test_uncertain_domain_requirements_are_not_applied(document, audit_pair, policy):
    act, = document(*audit_pair(policy))['approvals']
    assert act['channel'] is None


RECORD = (MAIL.replace('Tổ đội số 1', 'Biên bản nghiệm thu khối lượng số 019') +
          'BIÊN BẢN NGHIỆM THU KHỐI LƯỢNG SỐ 019\n'
          'Mã | Nội dung | Lý trình | Đơn vị | Khối lượng\n'
          'TN | Rãnh phải tuyến | Km1+030–Km1+200 | m | 110,5\n'
          'TN | Rãnh trái tuyến | Km1+030–Km1+200 | m | 102,0\n')
CORRECTION = (MAIL.replace('Thư 7', 'Thư 8').replace('Tổ đội số 1', 'Re: Biên bản nghiệm thu khối lượng số 019') +
              'Gửi lại trang 2 bản số 019 đã sửa: dòng rãnh trái tuyến đoạn Km1+030–Km1+200 '
              'sửa thành 97,5 m, hai bên đã ký cạnh chỗ sửa.')


def test_resent_page_pairs_only_with_same_record_and_side_without_replacing_quantity(document, audit_pair):
    report = document(*audit_pair(RULES, RECORD + CORRECTION))
    change, = report['corrections']
    assert change['validity'] == 'undetermined' and change['page'] == '2' and change['record'] == '019'
    assert change['target_hint'] == {'via': 'subject_only', 'candidate': '1:1'}
    assert change['possible_row'] == dict(block='1:10', code='TN', raw='102,0', unit='m')
    assert change['replacement']['raw'] == '97,5' and 'initials' in change['missing']
    assert not report['published'] and not report['approvals']


@pytest.mark.parametrize('old,new', [
    ('Rãnh phải', 'Rãnh trái'), ('trái tuyến đoạn', 'đoạn'), ('bản số 019', 'bản số 020'),
    ('đoạn Km1+030', 'đoạn Km2+030'), ('m, hai', 'm2, hai'), ('97,5 m', '97.5 m'),
    ('SỐ 019', 'SỐ 002'), ('Re: Biên bản', 'Re: Bản khác'), ('97,5 m', '97,5 m hoặc sửa thành 90 m'),
])
def test_unsupported_or_ambiguous_corrections_leave_target_open(document, audit_pair, old, new):
    body = (RECORD + CORRECTION).replace(old, new)
    change, = document(*audit_pair(RULES, body))['corrections']
    assert change['possible_row'] is None and change['validity'] == 'undetermined'


def test_estimated_quantities_in_plain_text_are_not_labelled_observations():
    first, second = annotated('Khối lượng tạm tính\n50')
    assert kinds(first) == ['estimate'] and not kinds(second)


@pytest.mark.parametrize('suffix,expected', [
    ('không dùng khối lượng tạm tính.', ['formula']),
    ('không sử dụng số liệu ước tính.', ['formula']),
    ('không dùng khối lượng tạm tính; tổng hiện tại ước tính 15 m.', ['formula', 'estimate']),
    ('tạm tính 50 m theo bản vẽ.', ['formula', 'estimate']),
])
def test_exclusion_of_estimates_does_not_turn_a_formula_into_an_estimate(suffix, expected):
    row = annotated('Điều 1. Quy tắc\n1.1. Số lượng = tổng khối lượng đã nghiệm thu; ' + suffix)[1]
    assert kinds(row) == expected
