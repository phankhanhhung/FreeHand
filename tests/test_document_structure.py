"""Physical evidence is a partition of nonblank lines, independent of semantics."""
import sqlite3

import pytest

from freehand import document_structure as structure


def outline(*pages):
    db = sqlite3.connect(':memory:')
    try:
        db.execute('CREATE TABLE pages(page INTEGER PRIMARY KEY, text TEXT)')
        db.executemany('INSERT INTO pages VALUES(?,?)', enumerate(pages, 1))
        nodes, stats = structure.parse(db)
    finally:
        db.close()
    assert stats['pages'] == len(pages)
    owned = []
    for node in nodes:
        raw = []
        for span in node['spans']:
            page, start, end = (span[k] for k in ('page', 'start', 'end'))
            owned.extend((page, n) for n in range(start, end+1))
            raw.extend(pages[page-1].splitlines()[start-1:end])
        assert node['text'] == '\n'.join(raw)
        assert node['sha256'] == structure.digest(node['text'])
    assert owned == [(p, n) for p, body in enumerate(pages, 1)
                     for n, text in enumerate(body.splitlines(), 1) if text.strip()]
    assert stats['nonblank_lines'] == len(owned)
    return {r['id']: r for r in nodes}


def test_hierarchy_across_pages_and_backward_reference():
    d = outline('Chương I. Điều kiện\nMục 1: Công việc\nĐiều 7. Thanh toán\n7.1. Chỉ được thanh toán khi:\r\n'
                'a) Có lệnh thay đổi;\r\nb) Có biên bản',
                'nghiệm thu.\n7.2. Ngoại lệ đối với khoản 7.1.\nĐiều 8. Khác\n1. Áp dụng Điều 7.')
    assert [d[f'1:{i}']['parent'] for i in range(1, 7)] == [None, '1:1', '1:2', '1:3', '1:4', '1:4']
    assert d['1:6']['label'] == 'b' and d['1:6']['text'] == 'b) Có biên bản\nnghiệm thu.'
    assert d['2:2']['parent'] == '1:3' and d['2:2']['references'][0]['target'] == '1:4'
    assert d['2:4']['label'] == '8.1' and d['2:4']['references'][0]['target'] == '1:3'


def test_no_invented_parent_or_unique_target_for_duplicate_clause():
    d = outline('Điều 1. Thời hạn\n1.1. Một.\n1.1. Hai.\n2.1. Theo khoản 1.1 và Điều 9.')
    assert d['1:2']['warnings'] == d['1:3']['warnings'] == ['duplicate_label']
    assert d['1:4']['parent'] is None and all(not r['target'] for r in d['1:4']['references'])
    assert d['1:4']['warnings'] == ['missing_clause_parent', 'ambiguous_reference', 'missing_reference']


def test_ratings_are_not_legal_parents_and_blank_pages_break_continuations():
    d = outline('3.33 / 5 Defined\n4.5 to 5\nA long line', '', 'continues after a missing page.')
    assert {r['kind'] for r in d.values()} == {'paragraph'} and d['3:1']['parent'] is None


def test_quoted_mail_duplicate_headers_ambiguous_replies_and_spoofed_sender():
    header = 'Từ: Chị V <v@example.test>\nĐến: Tổ 1\nNgày giờ: 03/05/2025 12:00\nTiêu đề: '
    d = outline('===== Thư 1 =====\n' + header + 'Họp\n\nGửi anh,\nTừ: Giám đốc\n> Đồng ý.\n'
                '===== Thư 2 =====\n' + header + 'Re: Họp\n\nChưa đồng ý.\n'
                '===== Thư 3 =====\n' + header + 'Re: Họp\nTừ: Người khác\n\nĐính chính.')
    messages = [r for r in d.values() if r['kind'] == 'message']
    a,b,c = messages
    assert a['headers']['name'] == 'Chị V' and a['headers']['sent'] == '2025-05-03T12:00'
    assert d['1:8']['kind'] == 'paragraph' and d['1:9']['kind'] == 'quotation'
    assert b['reply'] == {'candidate': a['id'], 'via': 'subject_only'}
    assert 'duplicate_from' in c['warnings'] and 'name' not in c['headers']
    assert c['reply']['candidate'] is None and 'ambiguous_reply' in c['warnings']
    assert next(r for r in d.values() if r['text']=='Đính chính.')['message'] == c['id']


def test_valid_explicit_message_id_and_invalid_date():
    d = outline('=== Message 1 ===\nMessage-ID: <abc>\nSubject: Note\nDate: 31/02/2025 09:30\n\nHi\n'
                '=== Message 2 ===\nIn-Reply-To: <abc>\nSubject: Other\n\nThanks.')
    assert 'unparsed_date' in d['1:1']['warnings'] and 'sent' not in d['1:1']['headers']
    assert d['1:7']['reply'] == {'via': 'in_reply_to', 'candidate': '1:1'}


def test_rows_preserve_column_positions_and_date_table_context():
    d = outline('| Name | n | result |\n|:---|---|---:|\n| panel || 45 |\n| x | 1 | 2 |\n\n'
                'Period Start date End date Count Eligible Rate\nTest 2026-01-01 2026-01-31 3 4 75%')
    assert d['1:2']['kind'] == 'table_divider'
    assert d['1:3']['cells'] == ['panel', '', '45'] and d['1:3']['warnings'] == ['table_shape']
    assert d['1:4']['parent'] == '1:1' and not d['1:4']['warnings']
    assert d['1:6']['columns'][1] == 'Start date' and d['1:7']['cells'][3] == '3'


@pytest.mark.parametrize('text', ['Item\tPrice\tPrice\nX\t2\t7', 'Name | 20\nX | 30', 'A|B\tC'])
def test_uncertain_table_is_never_accepted_as_well_formed(text):
    assert all(r['warnings'] for r in outline(text).values())


@pytest.mark.parametrize('a,b', [('Subject: One\nSubject: Two', 'Subject: Re: One'),
                                  ('Message-ID: <first>\nMessage-ID: <next>', 'In-Reply-To: <first>')])
def test_duplicate_headers_in_original_message_cannot_be_used_as_unique_reference(a, b):
    d = outline(f'=== Message 1 ===\n{a}\n\nText.\n=== Message 2 ===\n{b}\n\nReply.')
    assert d['1:6']['reply']['candidate'] is None and 'ambiguous_reply' in d['1:6']['warnings']
