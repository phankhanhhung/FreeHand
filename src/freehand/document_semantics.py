"""Conservative Vietnamese evidence cues. These are typed review candidates, never confirmed assertions."""
from __future__ import annotations

from datetime import datetime
import re
import unicodedata

from freehand.artifacts import normalized
from freehand.document_structure import REPLY

PREFIX = re.compile(r'^(?:(?:\d+(?:\.\d+)*[.):]|\(?[a-zđ]\)|[•–*-])\s+)', re.I)
REPRESENTATIVE = re.compile(r'\b(Đại diện (?:Chủ đầu tư|Nhà thầu|Bên [A-Z]))\s*:\s*(?:(?:ông|bà) )?'
                            r'([^,.:;()]{2,100})', re.I)
ROLES = re.compile(r'\bĐại diện (?:Chủ đầu tư|Nhà thầu|Bên [A-Z])\b', re.I)
PERSON = r'(?:ông|bà)\s+([^,;:.()]{1,80}?)'
ACTS_FOR = re.compile(r'^' + PERSON + r'\s+(?:là )?đại diện (?:cho |của )?([^,;:.()]{2,150})', re.I)
NEGATIVE_ROLE = re.compile(r'^([^,;:.()]{2,140}) không phải (?:là )?(Bên [a-z]|Chủ đầu tư|Nhà thầu)\b', re.I)
SCOPES = {'đơn giá': 'unit_price', 'khối lượng': 'quantity', 'công việc phát sinh': 'extra_work',
          'ngày hoàn thành': 'completion_date', 'gia hạn': 'extension'}
PLAIN_DATE = r'\d{1,2}/\d{1,2}/\d{4}'
DELEGATE = re.compile(r'\b' + PERSON + r'\s+được (?:ủy|uỷ) quyền\b', re.I)
FROM = re.compile(r'\btừ (?:ngày )?(' + PLAIN_DATE + r')\b', re.I)
UNTIL = re.compile(r'\bđến (?:hết )?(?:ngày )?(' + PLAIN_DATE + r')\b', re.I)
DEADLINE = re.compile(r'\b(trong(?: vòng| thời hạn)?|không quá|không dưới|ít nhất|chậm nhất)\s+'
                      r'(\d{1,6})\s+(ngày|giờ|tuần|tháng)( làm việc| theo lịch| lịch)?\b', re.I)
START = re.compile(r'\b(?:kể )?từ (?:khi |ngày )?([^.,;]{1,150})', re.I)
NOTIFY = re.compile(r'^([^.,;]{1,90}?) phải thông báo (?:cho |tới )?(.{1,100}?) (?=trong |chậm nhất |không quá )', re.I)
MEASUREMENT = re.compile(r'(?<![\w.,−+\-/])([−-]?\d+(?:[.,]\d+)*)\s*'
                         r'(đồng(?:/\w+)?|vnd|m[23²³]|%)(?!\w)', re.I)
EXCLUDED_ESTIMATE = re.compile(r'\bkhông (?:dùng|sử dụng|lấy) (?:khối lượng |số liệu )?'
                               r'(?:ước tính|tạm tính|ước lượng)\b')
PROPOSE = re.compile(r'\b(?:đề nghị|đề xuất|kiến nghị|xin (?:phê duyệt|chấp thuận)|kính trình)\b', re.I)
APPROVE = re.compile(r'\b(?:đồng ý|chấp thuận|phê duyệt|(?<!độ )nhất trí)\b', re.I)
DENY = re.compile(r'\b(?:(?:không|chưa|chẳng) (?:thể |được |hề )?(?:chấp thuận|phê duyệt|đồng ý|nhất trí|'
                  r'đề nghị|đề xuất)|bác bỏ|từ chối)\b', re.I)
CONDITION = re.compile(r'\b(?:nếu|if|chỉ (?:[^.;:]{1,90} )?khi|trong trường hợp|có hiệu lực khi|có giá trị khi|'
                       r'với điều kiện|must|shall|provided that)\b', re.I)
EXCEPTION = re.compile(r'\b(?:(?<!khấu )trừ khi|ngoại lệ|trừ trường hợp|ngoại trừ|unless|except when)\b', re.I)
PROHIBIT = re.compile(r'\b(?:không được|nghiêm cấm|cấm|must not|shall not)\b', re.I)
PERMIT = re.compile(r'\b(?:được quyền|có quyền|được phép|may)\b', re.I)
# In construction logs, 'phải' often identifies the right side of the road, not a duty.
SIDE = re.compile(r'\b(?:(?<!các )(?<!hai )(?<!một )(?<!mỗi )bên phải|(?:tay|lề|nửa|phía|vế|làn|mép|rãnh) phải|'
                  r'phải (?:tuyến|đường))\b', re.I)
MUST = re.compile(r'\b(?:phải|có nghĩa vụ|có trách nhiệm|must|shall)\b', re.I)

CHANNEL = re.compile(r'^Thư điện tử từ tên miền (.{1,900}?) là văn bản giao dịch(?:\.|$)', re.I)
DOMAIN = re.compile(r'@([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?: \([^()@]{1,100}\))?', re.I)
RESENT = re.compile(r'^Gửi lại trang (\d{1,4}) bản số (\d{1,9}) đã sửa:', re.I)
SEGMENT = re.compile(r'\bKm\d{1,5}\+\d{3}[-–]Km\d{1,5}\+\d{3}\b', re.I)
SIDE_OF_ROAD = re.compile(r'\b(trái|phải) tuyến\b', re.I)
NEW_MEASURE = re.compile(r'\bsửa thành (\d{1,12}(?:,\d{1,4})?) (m[23²³]?)(?=[,.] |\.$|$)', re.I)


def replacement(text: str) -> dict | None:
    # A quantity update can only be compared when the affected segment and side are unambiguous.
    parts = [rx.findall(text) for rx in (SEGMENT, SIDE_OF_ROAD, NEW_MEASURE)]
    if text.count('sửa thành') != 1 or any(len(x) != 1 for x in parts):
        return None
    segment, side, (value, unit) = (x[0] for x in parts)
    return dict(segment=segment, side=side, raw=value, unit=unit)


def proposal(kind: str, *missing: str, **attributes) -> dict:
    return dict(kind=kind, status='proposed', missing=list(missing), **attributes)


def actions(s: str) -> list[str]:
    return [key for text, key in SCOPES.items() if text in s]


def period(text: str) -> dict:
    result = {'start': None, 'end': None}
    for key, pattern in [('start', FROM), ('end', UNTIL)]:
        hits = pattern.findall(text)
        if len(hits) == 1:
            try:
                result[key] = datetime.strptime(hits[0], '%d/%m/%Y').date().isoformat()
            except ValueError:
                pass
    if result['start'] and result['end'] and result['end'] < result['start']:
        return {'start': None, 'end': None}
    return result


def deadline(text: str) -> dict | None:
    match = DEADLINE.search(text)
    if not match:
        return None
    unit = {'ngày': 'day', 'giờ': 'hour', 'tuần': 'week', 'tháng': 'month'}[normalized(match[3])]
    calendar = 'unknown'
    if match[4]:
        calendar = 'business' if normalized(match[4]) == 'làm việc' else 'calendar'
    bound = 'minimum' if normalized(match[1]) in ('không dưới', 'ít nhất') else 'maximum'
    value = dict(value=int(match[2]), unit=unit, calendar=calendar, bound=bound)
    if m := START.search(text[match.end():]):
        value['trigger'] = m[1].strip()
    return value


def relations(text: str, folded: str):
    if m := NEGATIVE_ROLE.match(text):
        yield proposal('relationship', 'entity_identity', relation='different_from', subject=m[1], target=m[2])
        return
    if any(x in folded for x in ('không phải', 'không còn', 'chưa được', 'không được', 'không đại diện')):
        return
    for m in REPRESENTATIVE.finditer(text):
        if m[2].strip() and m[2].strip()[0].isupper():
            yield proposal('relationship', 'entity_identity', relation='represents', subject=m[2].strip(), target=m[1])
    if m := ACTS_FOR.match(text):
        yield proposal('relationship', 'entity_identity', relation='represents', subject=m[1], target=m[2].strip())


def classify(block: dict, message: dict | None):
    kind = block['kind']
    if kind in ('message', 'quotation', 'table_header', 'table_divider', 'opaque', 'article', 'chapter', 'section'):
        return
    if kind == 'table_row':
        if not block['warnings']:
            yield proposal('table_record', 'column_meaning', 'unit_and_scope', header=block['parent'])
        return
    if kind == 'heading' and not message:
        return
    text = PREFIX.sub('', ' '.join(unicodedata.normalize('NFC', block['text']).split()))
    folded = normalized(text)
    subject = REPLY.sub('', normalized(message['headers'].get('subject', ''))) if message else ''
    if folded.endswith(':') and not (MUST.search(text) or CONDITION.search(text) or 'chỉ được' in folded):
        return
    if message and (resent := RESENT.match(text)):
        yield proposal('correction', 'target', 'initials', 'effective_date', page=resent[1], record=resent[2],
                       replacement=replacement(folded))
        return
    if not message and (channel := CHANNEL.match(text)):
        parts = [DOMAIN.fullmatch(part.strip()) for part in channel[1].split(',')]
        if all(parts):
            yield proposal('email_domains', 'effectivity', domains=[part[1].lower() for part in parts])
        return
    if any(x in folded for x in ('đã bị rút lại', 'thu hồi', 'rút lại', 'hủy bỏ', 'huỷ bỏ')):
        yield proposal('revocation', 'target', 'effective_date')
        return
    if ('đính chính' in folded or 'thay thế văn bản' in folded or
            ('sửa lại' in folded and any(s in folded for s in ('số liệu', 'văn bản', 'ghi nhầm', 'biên bản')))):
        yield proposal('correction', 'target', 'effective_date')
        return
    # Disallowing provisional quantities in a formula does not make the formula itself provisional.
    observed = EXCLUDED_ESTIMATE.sub('', folded) if kind == 'clause' and '=' in text else folded
    if any(x in observed for x in ('chưa nghiệm thu', 'ước tính', 'tạm tính', 'ước lượng')):
        yield proposal('estimate', 'accepted_measurement')
        return
    if ('dự thảo' in subject or 'chưa ký' in subject or (message and 'dự thảo' in folded)
            or folded.startswith(('dự thảo', 'ví dụ:', 'chưa ký'))):
        yield proposal('claim', 'final_document', context='draft_or_example')
        return
    if DENY.search(text) and not PROHIBIT.search(text):
        yield proposal('denial', 'scope')
        return
    if any(x in folded for x in ('cho rằng', 'tuyên bố rằng', 'theo lời', 'khẳng định rằng')):
        yield proposal('claim', 'corroboration')
        return
    request, approval = PROPOSE.search(text), APPROVE.search(text)
    if approval and (not request or approval.start() < request.start()):
        if subject.startswith(('biên bản', 'nhật ký', 'fw:', 'fwd:')) or folded.startswith('kết luận:'):
            yield proposal('claim', 'signed_record', context='reported', speech_act='approval', actions=actions(folded))
            return
    if request:
        yield proposal('proposal', 'acceptance', actions=actions(folded))
        return
    if not message:
        yield from relations(text, folded)
    if m := DELEGATE.search(text):
        if 'nếu ' not in folded and 'không ' not in folded:
            dates = period(text)
            missing = [k + '_date' for k, v in dates.items() if not v]
            yield proposal('authorization', 'grantor_authority', *missing, subject=m[1], actions=actions(folded),
                           effective=dates)
        return
    if not message and 'có thẩm quyền' in folded:
        left, _, right = folded.partition('có thẩm quyền')
        if not left.endswith(('không ', 'chưa ')):
            roles = ROLES.findall(text[:len(left)])
            scope = actions(right.split('.')[0])
            yield proposal('authority_rule', 'effectivity', exclusive=left.startswith('chỉ '), roles=roles,
                           actions=scope)
        return
    condition = CONDITION.search(text)
    required = MUST.search(SIDE.sub('', text)) and 'không phải' not in folded
    if (approval and not condition and not required and not PERMIT.search(text)
            and not EXCEPTION.search(text) and not PROHIBIT.search(text)):
        if any(x in folded for x in ('?', '“', '”', '"', 'nội dung họp', 'biên bản', 'chờ ', 'sẽ ', 'yêu cầu ',
                                     'kết luận:', 'có thể ', 'đề xuất ', 'khi ', 'ý kiến của ')):
            yield proposal('claim', 'direct_statement')
        else:
            yield proposal('approval', 'authority', 'effectivity', actions=actions(folded))
        return
    if PROHIBIT.search(text):
        yield proposal('prohibition', 'scope')
    elif required:
        fields = {}
        if match := NOTIFY.search(text):
            fields.update(subject=match[1], action='notify', recipient=match[2])
        yield proposal('obligation', 'scope', **fields)
    elif PERMIT.search(text):
        yield proposal('permission', 'scope')
    elif condition or (' khi' in folded and kind == 'clause'):
        yield proposal('rule', 'conditions_and_effect', actions=actions(folded))
    elif ' nghĩa là ' in folded or ' được hiểu là ' in folded or ' là ngày ' in folded:
        yield proposal('definition', 'scope')
    if EXCEPTION.search(text):
        yield proposal('exception', 'rule_scope')
    if not message and '=' in text and any(op in text for op in ('×', '−', '+', 'tổng ', ' / ', ' * ')):
        yield proposal('formula', 'unit_and_scope')
    elif kind == 'statement' and not message and not condition:
        yield proposal('statement', 'binding')


def candidates(block: dict, message: dict | None):
    # Keep the text governing an exception, denial or quoted act intact. Split independent notices only.
    raw = block['text']
    if (message and block['kind'] in ('paragraph', 'item') and ';' in raw and PROPOSE.search(raw)
            and MUST.search(SIDE.sub('', raw)) and not (DENY.search(raw) or CONDITION.search(raw)
                                                       or EXCEPTION.search(raw) or PROHIBIT.search(raw))
            and not any(c in raw.casefold() for c in ('“', '”', '"', 'cho rằng', 'đính chính', 'thu hồi',
                                                       'chưa nghiệm thu', 'ước tính', 'dự thảo', 'rút lại'))):
        acts = []
        for part in raw.split(';'):
            for act in classify(dict(block, text=part), message):
                acts.append(dict(act, quote=part.strip()))
        if {a['kind'] for a in acts} == {'proposal', 'obligation'}:
            yield from acts
            return
    yield from classify(block, message)


def labelled_integer(block, prior):
    if not prior or 'message' in block or block['kind'] != 'paragraph' or block['warnings']:
        return None
    if prior['kind'] not in ('paragraph', 'heading') or prior['warnings'] or prior.get('candidates'):
        return None
    if ('\n' in prior['text'] or prior['parent'] != block['parent'] or not re.fullmatch(r'0|[1-9][0-9]{0,17}',
                                                                                      block['text'].strip())):
        return None
    a, b = prior['spans'][0], block['spans'][0]
    label = prior['text'].strip()
    if (a['page'] != b['page'] or a['end'] + 1 != b['start'] or not 1 < len(label) <= 120
            or not label[0].isalpha() or label.endswith(('.', ':', '?', '!'))):
        return None
    return proposal('labelled_integer', 'meaning', 'unit_and_scope', label=prior['id'])


def annotate(blocks: list[dict]) -> None:
    messages = {b['id']: b for b in blocks if b['kind'] == 'message'}
    for j, block in enumerate(blocks):
        message = messages.get(block.get('message'))
        items = list(candidates(block, message))
        if not items and j and (pair := labelled_integer(block, blocks[j-1])):
            items.append(pair)
        if not items:
            continue
        block['candidates'] = items
        raw = block['text']
        for i, item in enumerate(items, 1):
            item['id'] = f"{block['id']}#{i}"
            if message:
                item['message'] = message['id']
                item['missing'].append('sender_identity')
            cue = item.get('quote', raw)
            if item['kind'] in ('obligation', 'permission', 'rule', 'prohibition') and (due := deadline(cue)):
                item['deadline'] = due
                if due['unit'] == 'day' and due['calendar'] == 'unknown':
                    item['missing'].append('calendar_definition')
                if 'trigger' not in due:
                    item['missing'].append('trigger')
        if block['kind'] != 'table_row' and (measures := MEASUREMENT.findall(raw)):
            block['measurements'] = [dict(raw=num, unit=unit) for num, unit in measures]
