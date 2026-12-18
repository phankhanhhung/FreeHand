"""Span and context invariants of semantic extraction, independent of legal validity or K inference."""
from __future__ import annotations

import json
import unicodedata

import pytest

from freehand import document_ir, document_review, document_semantics
import test_document_ir as ir_test
from test_document_ir import MAIL, annotated
from test_document_structure import outline

document, audit_pair = ir_test.document, ir_test.audit_pair


def items(source):
    return [c for b in annotated(source) for c in b.get('candidates', ())]


@pytest.mark.parametrize('body,expected', [
    ('Ban chấp thuận hoàn phí; trừ khi phiếu đã hết hạn.', [('claim', 'conditional')]),
    ('Ban đồng ý đơn giá. Với điều kiện hai đại diện ký.', [('claim', 'conditional')]),
    ('Ban đồng ý đơn giá.\n\nChỉ khi có đủ hai chữ ký.', [('claim', 'conditional')]),
    ('Ban đồng ý đơn giá, miễn là có chữ ký.', [('claim', 'conditional')]),
    ('Board agrees, subject to signature.', [('claim', 'conditional')]),
    ('Nhà thầu không được đưa thông báo phê duyệt vào bản nháp.', [('prohibition', 'direct')]),
    ('Người dùng may lại vải bên phải tuyến.', []),
    ('Chúng tôi gửi thư phê duyệt ngày 4/5/2025.', [('claim', 'uncertain')]),
    ('Ban không đồng ý hoàn phí; tôi chấp thuận đối trừ.', [('denial', 'direct'), ('approval', 'direct')]),
    ('Đề nghị xem xét; bên kia phải gửi giấy.', [('proposal', 'direct'), ('obligation', 'direct')]),
    ('Nếu bên kia phải gửi giấy thì tôi chấp thuận.', [('rule', 'direct')]),
    ('Theo báo cáo, bà An được ủy quyền duyệt đơn giá.', [('claim', 'reported')]),
    ('\'Ban đồng ý đơn giá; Bên A được phép chi.\'', [('claim', 'reported')]),
    ('Đính chính khối lượng nhưng không thu hồi văn bản.', [('correction', 'direct')]),
    ('Đề nghị thu hồi văn bản số 4.', [('proposal', 'direct')]),
    ('Đề nghị chưa được chấp thuận.', [('denial', 'direct')]),
    ('Chúng tôi chưa thu hồi quyết định.', [('claim', 'uncertain')]),
    ('Nhà thầu không phải là Bên A.', []),
    ('Nhà thầu không phải nộp bản cứng.', [('exemption', 'direct')]),
])
def test_context_can_downgrade_candidate_without_changing_other_clauses(body, expected):
    got = items(MAIL + body)
    assert [(c['kind'], c['context']) for c in got] == expected
    assert all(c['status'] == 'proposed' and 'sender_identity' in c['missing'] for c in got)


def test_report_speaker_remains_distinct_from_header_sender():
    b = annotated(MAIL + 'Ban cho biết “giám đốc đồng ý”.')
    c, = b[-1]['candidates']
    assert (c['kind'], c['speaker'], c['speech_act']) == ('claim', 'Ban', 'approval')
    assert c['message'] == b[0]['id'] and b[0]['headers']['name'] != c['speaker']


def test_scope_lists_or_fallback_do_not_supply_converse_or_approval():
    code = ('Điều 1. Hoàn phí\n1.1. Chỉ trả khi hội đủ các điều kiện sau:\n(a) Có phiếu.\n(b) Có chữ ký.\n'
            '1.2. Phiếu có hiệu lực khi (a) có mã, hoặc (b) có dấu.\n'
            '1.3. Đơn chỉ có hiệu lực khi Kế toán chấp thuận; nếu không, đơn không có hiệu lực.')
    root, a, b, alt, fallback = items(code)
    assert root['conditions'][0]['mode'] == 'necessary' and root['condition_join'] == 'all'
    assert root['condition_items'] == [a['id'], b['id']] and a['governor'] == b['governor'] == root['id']
    assert (alt['conditions'][0]['join'], alt['conditions'][0]['alternatives']) == ('any', ['có mã', 'có dấu'])
    assert fallback['kind'] == 'rule' and fallback['fallback'] == 'đơn không có hiệu lực'
    assert fallback['conditions'][0]['text'] == 'Kế toán chấp thuận'


def test_exception_is_linked_and_its_number_is_not_part_of_the_main_duty():
    duty, exception = items('Bên A phải nộp 5 bộ trong vòng 3 ngày, trừ khi đã giao 2 bộ.')
    assert duty['kind'] == 'obligation' and duty['deadline']['value'] == 3
    assert [q['raw'] for q in duty['quantities']] == ['5', '3']
    assert exception['governor'] == duty['id'] and exception['quote'].startswith('trừ khi')
    assert exception['exception'] == 'đã giao 2 bộ'


def test_if_then_does_not_split_commas_in_an_item_list():
    rule, = items('Nếu người nhận chưa kiểm tra mã, nhãn và hóa đơn thì chủ kho phải gửi báo cáo.')
    assert rule['kind'] == 'rule' and rule['effect'] == 'chủ kho phải gửi báo cáo'
    assert rule['conditions'][0]['text'] == 'người nhận chưa kiểm tra mã, nhãn và hóa đơn'
    unknown, = items('Nếu thiếu phiếu, thiếu chữ ký, nhóm kiểm tra ghi vào sổ.')
    assert 'effect' not in unknown and 'condition_effect_boundary' in unknown['missing']


@pytest.mark.parametrize('text,raw,unit,scope', [
    ('Số dư đo được: −7 kg.', '−7', 'kg', None),
    ('Đề nghị không quá 4,5 triệu đồng.', '4,5', 'triệu đồng', 'at_most'),
    ('Đề nghị giá 1.234,50 đồng / m².', '1.234,50', 'đồng/m2', None),
    ('Đề nghị giá 1.000–2.000 đồng/m3.', '1.000', 'đồng/m3', 'range'),
    ('Báo cáo ước tính khoảng 5 kg.', '5', 'kg', 'approximate'),
    ('Chỉ trả khi số lượng vượt 30 bộ.', '30', 'bộ', 'greater_than'),
])
def test_quantities_are_located_raw_tokens_not_interpreted_numbers(text, raw, unit, scope):
    c, = items(text)
    q, = c['quantities']
    quote = c.get('quote', text)
    assert quote[q['start']:q['end']].startswith(raw)
    assert (q['raw'], q['unit'], q.get('comparison')) == (raw, unit, scope)


@pytest.mark.parametrize('text,expected', [
    ('từ 400.000 đến 420.000 đồng/m3', []), ('khoảng 420.000 đồng/m3', []),
    ('không quá 420.000 đồng/m3', []), ('≤ 420.000 đồng/m3', []),
    ('−420.000 đồng/m3', []), ('− 420.000 đồng/m3', []),
    ('420.000 đồng/m3', [dict(raw='420.000',unit='m3')]),
])
def test_numeric_term_in_price_screen_must_not_be_a_bound_or_range(text, expected):
    assert document_review.terms(text)['prices'] == expected


def test_precise_source_location_with_line_wrap_unicode_and_page_change():
    a = unicodedata.normalize('NFD', 'Đề nghị xem xét')
    wrap = '  đơn giá 420.000 đồng/m³'
    nodes = list(outline(f'Điều 1. Giá\n1.1. {a}', wrap+'; giá dự kiến khoảng 9 kg.').values())
    document_semantics.annotate(nodes)
    b = nodes[1]
    req, estimate = b['candidates']
    assert [req['kind'], estimate['kind']] == ['proposal', 'estimate']
    assert req['span']['first'] == dict(page=1,line=2,column=1)
    assert req['span']['after'] == dict(page=2,line=1,column=len(wrap)+1)
    for c in (req, estimate):
        pos = c['span']
        assert b['text'][pos['start']:pos['end']] == c['quote']
        for q in c['quantities']:
            assert c['quote'][q['start']:q['end']].startswith(q['raw'])


def test_context_cannot_cross_message_or_bypass_single_line_approval_guard(document, audit_pair):
    first = MAIL + 'Ban đồng ý đơn giá.\n\nVới điều kiện có biên bản.\n'
    second = MAIL.replace('Thư 7','Thư 8') + 'Ban đồng ý khối lượng.'
    rules = 'Chỉ Đại diện Bên A có thẩm quyền thống nhất đơn giá.'
    report = document(*audit_pair(rules, first + second))
    assert [x['message'] for x in report['approvals']] == ['8']
    assert report['evidence_gaps']['reported_approvals'] == ['1:7#1']


@pytest.mark.parametrize('change', ['span', 'comparison', 'qualifier', 'old_extractor'])
def test_scoped_evidence_is_reproduced_not_trusted(document, tmp_path, change):
    src, ir = tmp_path/'file.txt', tmp_path/'file.json'
    src.write_text(MAIL + 'Ban đồng ý đơn giá khoảng 42 đồng/kg.\n\nVới điều kiện có chữ ký.', encoding='utf-8')
    args = [src, '--doc', 'mail']
    stamp = document('extract', *args, '--out', ir)
    assert stamp['extractor'] == 2 and stamp['summary']['semantic_contexts'] == {'conditional': 1}
    data = json.loads(ir.read_text(encoding='utf-8'))
    c, = data['blocks'][1]['candidates']
    if change == 'span':
        c['span']['after']['column'] -= 1
    if change == 'comparison':
        c['quantities'][0].pop('comparison')
    if change == 'qualifier':
        c['qualifier_blocks'] = []
    if change == 'old_extractor':
        data['extractor'] -= 1
    ir.write_text(document_ir.encode(data), encoding='utf-8')
    document('validate', *args, '--ir', ir, error='extractor version' if change == 'old_extractor' else 'reproduce')


@pytest.mark.parametrize('body,kind,context', [
    ('Tôi chấp thuận khoản chi này kể từ ngày ký.', 'claim', 'conditional'),
    ('Ban đồng ý; quyết định này chỉ có hiệu lực khi có biên bản.', 'claim', 'conditional'),
    ('Đồng ý mức giá, nhưng chỉ áp dụng sau khi ký.', 'claim', 'conditional'),
    ('Tổ công tác nói rằng chủ trì đã đồng ý.', 'claim', 'reported'),
    ('As per the report, we approved the limit.', 'claim', 'reported'),
    ('Bộ phận thu phí đã duyệt khoản hoàn trả.', 'approval', 'direct'),
    ('Vui lòng xác nhận bản đề cương.', 'proposal', 'direct'),
    ('Xin cho ý kiến về báo cáo.', 'proposal', 'direct'),
])
def test_second_pass_patterns_are_not_automatically_assent(body, kind, context):
    c, = items(MAIL+body)
    assert (c['kind'], c['context']) == (kind, context)


def test_scope_of_bare_draft_heading_survives_subsections():
    body = 'Bản dự thảo\nĐiều 3. Hoàn phí\n3.1. Chủ kho có quyền thu lệ phí.'
    assert [c['context'] for c in items(body)] == ['draft_or_example','draft_or_example']


def test_example_scope_does_not_leak_into_next_page_or_heading():
    nodes = list(outline('EXAMPLE MEASURE\nPanel: Count = 20\n# DATA\nPanel: Count = 34\nEXAMPLE MEASURE\n'
                         'Panel: Count = 7', 'Minimum sample\n30').values())
    document_semantics.annotate(nodes)
    candidates = {b['text']: b.get('candidates', ()) for b in nodes}
    assert candidates['Panel: Count = 20'][0]['context'] == 'draft_or_example'
    assert candidates['Panel: Count = 7'][0]['context'] == 'draft_or_example'
    assert candidates['Panel: Count = 34'][0]['kind'] == 'statement'
    assert candidates['30'][0]['kind'] == 'labelled_integer'


@pytest.mark.parametrize('body', ['Làm theo biện pháp đã duyệt.', 'Bên em dùng đúng mẫu vít đã duyệt.',
                                 'Khối lượng hoàn thành theo bản vẽ thi công đã duyệt.',
                                 'Mức thu đã duyệt có trong báo cáo.'])
def test_past_participle_about_a_document_is_not_a_current_approval(body):
    assert all(c['kind'] != 'approval' for c in items(MAIL+body))
