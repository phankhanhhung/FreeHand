"""Bounded semantic extraction; an observed speech act is not a verified event or a K premise."""
from __future__ import annotations

from datetime import datetime
import re

from freehand.artifacts import normalized
from freehand.document_payload import (FALLBACK, QUALIFIED, UNLESS, alternatives, amendment, condition,
                                      definition, formula, quantities)
from freehand.document_spans import DEPENDENT, Location, View, fragments
from freehand.document_structure import REPLY

PREFIX = re.compile(r'^(?:(?:\d+(?:\.\d+)*[.):]|\(?[a-zđ]\)|[•–*-])\s+)', re.I)
REPRESENTATIVE = re.compile(r'\b(Đại diện (?:Chủ đầu tư|Nhà thầu|Bên [A-Z]))\s*:\s*(?:(?:ông|bà) )?'
                            r'([^,.:;()]{2,100})', re.I)
ROLES = re.compile(r'\bĐại diện (?:Chủ đầu tư|Nhà thầu|Bên [A-Z])\b', re.I)
PERSON = r'(?:ông|bà)\s+([^,;:.()]{1,80}?)'
ACTS_FOR = re.compile(r'^' + PERSON + r'\s+(?:là )?đại diện (?:cho |của )?([^,;:.()]{2,150})', re.I)
NEGATIVE_ROLE = re.compile(r'^([^,;:.()]{2,140}) không phải (?:là )?(Bên [a-z]|Chủ đầu tư|Nhà thầu)\b', re.I)
SCOPES = {'đơn giá': 'unit_price', 'khối lượng': 'quantity', 'công việc phát sinh': 'extra_work',
          'ngày hoàn thành': 'completion_date', 'gia hạn': 'extension', 'unit price': 'unit_price',
          'quantity': 'quantity', 'extra work': 'extra_work', 'completion date': 'completion_date'}
PLAIN_DATE = r'\d{1,2}/\d{1,2}/\d{4}'
FROM = re.compile(r'\btừ (?:ngày )?(' + PLAIN_DATE + r')\b', re.I)
UNTIL = re.compile(r'\bđến (?:hết )?(?:ngày )?(' + PLAIN_DATE + r')\b', re.I)
DELEGATE = re.compile(r'\b' + PERSON + r'\s+được (?:ủy|uỷ) quyền\b', re.I)
AUTHORITY = re.compile(r'\bcó thẩm quyền\b', re.I)
DEADLINE = re.compile(r'\b(trong(?: vòng| thời hạn)?|không quá|không dưới|ít nhất|chậm nhất|'
                      r'within|no (?:fewer|later|less|more) than|at (?:least|most))\s+(?:thời hạn \()?'
                      r'(\d{1,6})\s+(?:(business|calendar) )?(ngày|giờ|tuần|tháng|days?|hours?|weeks?|months?)'
                      r'( làm việc| theo lịch| lịch)?\b', re.I)
MORE_DURATION = re.compile(r'^\s*(?:,|hoặc|và|or|and)\s*\d+\s*(?:ngày|giờ|tuần|tháng|days?|hours?|weeks?|months?)\b',
                           re.I)
START = re.compile(r'^\s*\)?\s*(?:(?:kể )?từ(?: khi| ngày)?|after|from)\s+([^;!?]{1,160})', re.I)
NOTIFY = re.compile(r'^([^.,;]{1,90}?) phải thông báo (?:cho |tới )?(.{1,100}?) (?=trong |chậm nhất |không quá )', re.I)
PROPOSE = re.compile(r'\b(?:đề nghị|đề xuất|kiến nghị|yêu cầu|xin (?:phê duyệt|chấp thuận)|kính trình|'
                     r'(?:hãy|vui lòng|xin) (?:xác nhận|xem xét|cho ý kiến|gửi)|propose[sd]?|request[sd]?|recommend[sd]?)\b', re.I)
APPROVE = re.compile(r'\b(?:đồng ý|chấp thuận|phê duyệt|(?<!độ )nhất trí|'
                     r'approv(?:e[sd]?|ing)|agree[sd]?)\b', re.I)
SHORT_APPROVAL = re.compile(r'\b(?:(?<=đã )|(?<=vừa ))duyệt\b', re.I)
SHORT_ACTOR = re.compile(r'^(?:(?:anh|chị) [^:;]{1,40}: )?(?:tôi|chúng tôi|bên (?:tôi|em|a|b)|'
                         r'(?:ban|bộ phận|giám đốc|hội đồng)(?: [\w-]+){0,5}) (?:đã|vừa) $', re.I)
DENY = re.compile(r'\b(?:(?:không|chưa|chẳng|từ chối) (?:(?:thể|được|hề|chính thức) )?'
                  r'(?:chấp thuận|phê duyệt|đồng ý|nhất trí|đề nghị|đề xuất|duyệt)|bác bỏ|từ chối|'
                  r'(?:not|never) (?:yet )?(?:approved?|agreed?)|reject(?:s|ed)?)\b', re.I)
NON_ASSENT = re.compile(r'\b(?:không (?:có ý kiến|phản đối)|no objection|not opposed|does not object)\b', re.I)
PROHIBIT = re.compile(r'\b(?:không được|nghiêm cấm|cấm|must not|shall not|may not|is prohibited from)\b', re.I)
EXEMPT = re.compile(r'\b(?:không (?:cần|phải) (?:nộp|gửi|báo|trả|thay|kiểm tra|thông báo|thực hiện|xin|làm|tổ chức|giữ|lưu|đóng)|'
                    r'(?:is|are) not required to|need not|does not have to)\b', re.I)
PERMIT = re.compile(r'\b(?:được quyền|có quyền|được phép|(?:may|is allowed to|are allowed to) '
                    r'(?:request|file|inspect|use|return|enter|choose|apply|charge|pay|share|submit|access|keep))\b',
                    re.I)
SIDE = re.compile(r'\b(?:(?<!các )(?<!hai )(?<!một )(?<!mỗi )bên phải|(?:tay|lề|nửa|phía|vế|làn|mép|rãnh|cánh) phải|'
                  r'phải (?:tuyến|đường))\b', re.I)
MUST = re.compile(r'\b(?:phải|có nghĩa vụ|có trách nhiệm|must|shall|is required to|are required to)\b', re.I)
CORRECT = re.compile(r'\b(?:đính chính|thay thế văn bản|sửa lại (?=.{0,60}\b(?:số liệu|văn bản|ghi nhầm|biên bản)\b)|'
                     r'(?:corrects?|amends?) (?:the )?(?:record|figure|report))\b', re.I)
REVOKE = re.compile(r'\b(?:đã bị rút lại|thu hồi|rút lại|hủy bỏ|huỷ bỏ|revok(?:e[sd]?|ing)|rescind(?:s|ed)?)\b', re.I)
ESTIMATE = re.compile(r'\b(?:chưa nghiệm thu|ước tính|tạm tính|ước lượng|estimated|'
                      r'provisional|preliminary estimate|not (?:yet )?certified)\b', re.I)
PLANNED = re.compile(r'\b(?:dự kiến|forecast|expected|projected)\b', re.I)
EXCLUDED_ESTIMATE = re.compile(r'\bkhông (?:dùng|sử dụng|lấy) (?:khối lượng |số liệu )?'
                               r'(?:ước tính|tạm tính|ước lượng)\b', re.I)
NORM = re.compile(r'^mỗi ngày chậm\b|\b(?:phạt [−-]?\d|tiền phạt không quá )', re.I)
OBSERVATION = re.compile(r'\b(?:đã đo|đo được|đã ghi nhận|đã giao|đã nhận|đã thu|đã trả|đã chuyển|đã nghiệm thu|'
                         r'measured|recorded|received|observed|in total|as measured)\b', re.I)
DRAFT = re.compile(r'\b(?:dự thảo|bản nháp|chưa ký|unsigned|draft|mẫu minh họa)\b', re.I)
DRAFT_START = re.compile(r'^(?:bản dự thảo|dự thảo|bản nháp|chưa ký|ví dụ|giả sử|giả định|draft|example|'
                         r'hypothetically|for example|suppose)\b', re.I)
DRAFT_HEADER = re.compile(r'^(?:bản dự thảo|dự thảo|bản nháp|draft(?: version)?)(?:\s*[:–—-].*)?$', re.I)
REPORTED = re.compile(r'\b(?:nói (?:rằng|đã|sẽ|có thể)|cho rằng|tuyên bố rằng|theo lời|khẳng định rằng|cho biết|ghi nhận rằng|'
                      r'biên bản (?:ghi|nêu|cho biết)|(?:report|minutes|note) state[sd]? that|claims? that|'
                      r'according to|as (?:noted in|per) the (?:minutes|report|notes)|said that|states? that|reported that)\b|'
                      r'^(?:theo (?:biên bản|báo cáo|ghi chú|lời|thư|email|thông tin)\b|kết luận:)', re.I)
REPORT_SUBJECT = re.compile(r'^(?:biên bản|nhật ký|minutes|log\b|fw:|fwd:)', re.I)
HEDGE = re.compile(r'\b(?:sẽ|có thể|dự kiến|cân nhắc|chờ|mong|hy vọng|will|would|might|can|may|intend(?:s)? to|'
                   r'plan(?:s)? to|yet to|consider(?:s|ing)?|pending)\b', re.I)
NEGATED = re.compile(r'\b(?:không|chưa|chẳng|never|not)\b', re.I)
UNCERTAIN = re.compile(r'\b(?:nhưng|tuy nhiên|song cần|although|but|however|notwithstanding)\b', re.I)
QUOTED = re.compile('[“”"«»‘’]')
AVAILABLE = re.compile(r'\b(?:không có (?:giá trị|hiệu lực)|is (?:invalid|not effective))\b', re.I)
PENDING_REQUEST = re.compile(r'^\s*(?:chưa|không|đã) (?:được|bị)\b|^\s+(?:is|was|has been)\b', re.I)
NOUN_CUE = re.compile(r'\b(?:việc|quy trình|quyền|trạng thái|giấy|văn bản|phiếu|thư|ý kiến|hồ sơ|mẫu|lời|'
                      r'thông báo|sự|giấy tờ|bản ghi|decision|letter|authority to|status|power to|right to|'
                      r'process|form|about|for|of|to)'
                      r'\s*$', re.I)
REQUEST_NOUN = re.compile(r'\b(?:có|các|mọi|nhận(?: được)?|trong|theo|gồm|khi|một|của|về|nội dung|xem xét|'
                          r'a|an|the|each|on|this|that|any|received?|with)\s*$', re.I)
MODAL_FAIL = re.compile(r'\b(?:chưa có|không có|chưa được|không thể|đâu có|does not|did not|has not|is not|was not)\b',
                        re.I)
FRAME = re.compile(r'^\s*(?:\#\s*)?(?:(?:Điều|Mục|Chương|Article|Section|Chapter) [\w.]+[.:]? +)?', re.I)
ACT_TAIL = re.compile(r'\b(?:nhưng chỉ|chỉ có hiệu lực|có điều kiện|kể từ ngày|effective (?:on|after)|'
                      r'as of|contingent on|on condition)\b', re.I)
QUALIFIER_ONLY = re.compile(r'^(?:[,;:]\s*)?(?:với điều kiện|chỉ khi|subject to|provided that|only if)\b', re.I)
LIST = re.compile(r'\b(?:các điều kiện sau|những điều kiện sau|the following (?:conditions|criteria)|'
                  r'một trong các điều kiện)\b', re.I)
ANY = re.compile(r'\b(?:một trong|any (?:one )?of|ít nhất một)\b', re.I)
ALL = re.compile(r'\b(?:hội đủ|đầy đủ|tất cả|all of|all the|đồng thời)\b', re.I)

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
    return list(dict.fromkeys(key for text, key in SCOPES.items() if text in s))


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


def timing(text):
    hits = list(DEADLINE.finditer(text))
    if not hits:
        return None, False
    match = hits[0]
    if len(hits) > 1 or MORE_DURATION.match(text[match.end():]):
        return None, True
    label = match[4].lower()
    unit = {'ngày': 'day', 'giờ': 'hour', 'tuần': 'week', 'tháng': 'month'}.get(label, label.removesuffix('s'))
    calendar = (match[3] or 'unknown').lower()
    if match[5]:
        calendar = 'business' if normalized(match[5]) == 'làm việc' else 'calendar'
    minimum = normalized(match[1]) in ('không dưới', 'ít nhất', 'no fewer than', 'no less than', 'at least')
    result = dict(value=int(match[2]), unit=unit, calendar=calendar, bound='minimum' if minimum else 'maximum')
    if m := START.match(text[match.end():]):
        trigger = re.split(r'\b(?:trừ khi|unless|ngoại trừ|provided that)\b|,', m[1], maxsplit=1, flags=re.I)[0]
        if trigger := trigger.strip(' .:'):
            result['trigger'] = trigger
    return result, False


def deadline(text: str) -> dict | None:
    return timing(text)[0]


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


def unsafe_observation(text: str) -> bool:
    # A numeric cell alone cannot turn a draft, estimate or proposal into a measurement of an actual result.
    return bool((ESTIMATE.search(text) or DRAFT.search(text) or PROPOSE.search(text) or REPORTED.search(text)
                 or REVOKE.search(text) or DENY.search(text) or NON_ASSENT.search(text) or PLANNED.search(text)))


def actor(text, cue):
    if cue is None:
        return None
    head = re.sub(r'\b(?:(?:đã|vừa|sẽ|có thể|chính thức|chưa|không|hereby|have|has|will|may)\s*)+$',
                  '', text[:cue.start()].strip(), flags=re.I).strip(' ,;:')
    if head and len(head) <= 100 and not any(c in head for c in '=;:?!()“”"'):
        return head
    return None


def speech(kind, cue, text, context='direct', **attrs):
    if not attrs.get('speaker'):
        if subject := actor(text, cue):
            attrs['speaker'] = subject
    return proposal(kind, *{
        'proposal': ('acceptance',), 'approval': ('authority', 'effectivity'), 'denial': ('scope',),
        'claim': ('corroboration',),
    }[kind], context=context, actions=actions(normalized(text)), **attrs)


def report(text, cue, context, act=None):
    item = speech('claim', cue, text, context, **({'speech_act': act} if act else {}))
    if context == 'reported' and act == 'approval':
        item['missing'].append('signed_record')
    if context == 'draft_or_example':
        item['missing'].append('final_document')
    return item


def classify(text, kind, message, context, qualifiers, has_value):
    """Classify one clause-sized fragment. Do not infer that the cited content is true."""
    folded = normalized(text)
    request, approval, denial = PROPOSE.search(text), APPROVE.search(text), DENY.search(text)
    if not approval and (short := SHORT_APPROVAL.search(text)) and SHORT_ACTOR.fullmatch(text[:short.start()]):
        approval = short
    grant, authority = DELEGATE.search(text), AUTHORITY.search(text)
    resentment = RESENT.match(text) if message else None
    correction, revoke = resentment or CORRECT.search(text), REVOKE.search(text)
    law = condition(text)
    if qualifiers and not law:
        law = dict(mode='guard', text='')
    if (text.endswith(':') and not (law or MUST.search(text) or DRAFT_START.match(text))
            and not resentment):
        return
    if context == 'draft_or_example' or DRAFT_START.match(text):
        yield report(text, None, 'draft_or_example', 'approval' if approval else None)
        return
    if text.startswith(('"', "'", '“', '‘', '«')) and not (not message and definition(text)):
        yield report(text, None, 'reported', 'approval' if approval and not denial else None)
        return
    if REPORTED.search(text) or (context == 'reported' and not resentment
                                 and (approval or denial or request or grant or revoke)):
        yield report(text, REPORTED.search(text), 'reported', 'approval' if approval and not denial else None)
        return
    modal = tuple(m for m in (PROHIBIT.search(text), PERMIT.search(text), MUST.search(SIDE.sub(' ', text)),
                              EXEMPT.search(text)) if m)
    if (not message and AVAILABLE.search(text) and (not request or PENDING_REQUEST.match(text[request.end():]))
            and not revoke):
        yield proposal('rule', 'conditions_and_effect', actions=actions(folded), polarity='negative')
        return
    if not resentment and request and not PENDING_REQUEST.match(text[request.end():]) and (
            approval is None or request.start() <= approval.start()) and (
            not denial or denial.start() > request.start()) and not any(m.start() < request.start() for m in modal):
        # An embedded request (e.g. "chỉ khi có văn bản đề nghị") is not a sender's proposal.
        if not (law and law['mode'] in ('if_then', 'necessary', 'constitutive', 'fallback')):
            lead = text[:request.start()]
            if not (QUOTED.search(lead) or REQUEST_NOUN.search(lead.rstrip()) or '?' in text
                    or re.match(r'^(?:khi|nếu|if|when)\b', text, re.I)):
                if ESTIMATE.search(lead) or HEDGE.search(lead) or NEGATED.search(lead):
                    yield report(text, request, 'uncertain', 'proposal')
                else:
                    yield speech('proposal', request, text, 'conditional' if law else 'direct')
                return
    if not message and (channel := CHANNEL.match(text)) and not qualifiers:
        parts = [DOMAIN.fullmatch(part.strip()) for part in channel[1].split(',')]
        if all(parts):
            yield proposal('email_domains', 'effectivity', domains=[part[1].lower() for part in parts])
        return
    prohib = PROHIBIT.search(text)
    if (grant or authority or revoke or correction) and not prohib:
        trigger = min((m for m in (grant, authority, revoke, correction) if m), key=lambda m: m.start())
        # Some legal negative/conditional statements mention authority without granting it.
        if law and law['mode'] in ('if_then', 'necessary', 'constitutive', 'fallback'):
            yield proposal('rule', 'conditions_and_effect', actions=actions(folded))
            return
        lead = text[:trigger.start()]
        negative_grant = trigger is grant and NEGATED.search(grant[0])
        if ((law and not resentment) or HEDGE.search(lead) or NEGATED.search(lead) or '?' in text
                or QUOTED.search(lead) or NOUN_CUE.search(lead.rstrip()) or negative_grant):
            yield report(text, trigger, 'conditional' if law else 'uncertain',
                         'authorization' if trigger is grant else 'authority_rule' if trigger is authority else
                         'revocation' if trigger is revoke else 'correction')
            return
        if trigger is revoke:
            yield proposal('revocation', 'target', 'effective_date')
            return
        if trigger is correction:
            item = proposal('correction', 'target', 'effective_date')
            if resentment:
                item.update(page=resentment[1], record=resentment[2], replacement=replacement(folded))
                item['missing'].append('initials')
            if change := amendment(text):
                item['amendment'] = change
            yield item
            return
        if trigger is grant:
            dates = period(text)
            missing = [k + '_date' for k, v in dates.items() if not v]
            yield proposal('authorization', 'grantor_authority', *missing, subject=grant[1], actions=actions(folded),
                           effective=dates)
            return
        roles = ROLES.findall(lead)
        if not message and roles:
            yield proposal('authority_rule', 'effectivity', exclusive=normalized(lead).startswith('chỉ '),
                           roles=roles, actions=actions(normalized(text[trigger.end():])))
        return
    # A subsequent effective-date tail limits a performed act; it is not a general policy rule.
    qualified_act = (approval and ACT_TAIL.search(text[approval.end():]) and not denial
                     and not any(m.start() < approval.start() for m in modal)
                     and not re.search(r'\b(?:chỉ|nếu|if|only|khi)\b', text[:approval.start()], re.I))
    if qualified_act:
        yield report(text, approval, 'conditional', 'approval')
        return
    if law and law['mode'] in ('if_then', 'necessary', 'constitutive', 'fallback'):
        yield proposal('rule', 'conditions_and_effect', actions=actions(folded))
        return
    if not message and not law:
        yield from relations(text, folded)
    if result := definition(text):
        yield proposal('definition', 'scope', definition=result)
        return
    if not message and not re.match(r'^(?:nếu|if)\b', text, re.I):
        if result := formula(text):
            yield proposal('formula', 'unit_and_scope', formula=result)
            return
    observed = EXCLUDED_ESTIMATE.sub('', text)
    estimate = ESTIMATE.search(observed) or (PLANNED.search(observed) if has_value else None)
    if estimate and not (modal and min(m.start() for m in modal) < estimate.start()):
        yield proposal('estimate', 'accepted_measurement')
        return
    if NON_ASSENT.search(text):
        yield report(text, NON_ASSENT.search(text), 'uncertain', 'non_objection')
        return
    exempt = EXEMPT.search(text)
    required = not exempt and MUST.search(SIDE.sub('', text)) and 'không phải' not in folded
    permitted = PERMIT.search(text)
    if denial and not law and (not prohib or prohib.start() >= denial.start()):
        if '?' in text or HEDGE.search(text[:denial.start()]) or QUOTED.search(text[:denial.start()]):
            yield report(text, denial, 'uncertain', 'denial')
        else:
            yield speech('denial', denial, text, polarity='negative')
        return
    if approval and not (law and law['mode'] in ('if_then', 'necessary', 'constitutive', 'fallback')) and (
            not (prohib or exempt or required or permitted) or (law and law.get('effect', '').strip()
                                                                and APPROVE.search(law['effect']))):
        scope = text[:approval.start()]
        conditional = bool(law or UNLESS.search(text) or qualifiers or UNCERTAIN.search(text))
        unclear = bool('?' in text or QUOTED.search(scope) or HEDGE.search(scope) or NEGATED.search(scope) or
                       NOUN_CUE.search(scope.rstrip()) or MODAL_FAIL.search(scope) or
                       re.search(r'\b(?:biên bản|nội dung họp|ý kiến của)\b', scope, re.I))
        if conditional or unclear:
            yield report(text, approval, 'conditional' if conditional else 'uncertain', 'approval')
        else:
            yield speech('approval', approval, text)
        return
    if prohib:
        yield proposal('prohibition', 'scope', polarity='negative')
    elif exempt:
        yield proposal('exemption', 'scope', polarity='negative')
    elif required:
        fields = {}
        if match := NOTIFY.search(text):
            fields.update(subject=match[1], action='notify', recipient=match[2])
        yield proposal('obligation', 'scope', **fields)
    elif permitted:
        yield proposal('permission', 'scope')
    elif law and (law['mode'] != 'guard' or kind in ('clause', 'statement') or QUALIFIED.search(text)
                  or re.match(r'^(?:nếu|if|trong trường hợp)\b', text, re.I)):
        yield proposal('rule', 'conditions_and_effect', actions=actions(folded))
    elif not message and has_value and NORM.search(text):
        yield proposal('rule', 'conditions_and_effect', actions=actions(folded))
    elif has_value and (observation := OBSERVATION.search(text)):
        if NEGATED.search(text[:observation.start()]) or QUOTED.search(text[:observation.start()]):
            yield report(text, observation, 'uncertain', 'observation')
        else:
            yield proposal('observation', 'verification', 'unit_and_scope')
    elif kind == 'statement' and not message and not (law or QUOTED.match(text) or NEGATED.search(text)):
        yield proposal('statement', 'binding')


def evidence(item, block, location, start, end):
    item['span'] = location.range(start, end)
    if (start, end) != (0, len(block['text'])):
        item['quote'] = block['text'][start:end]


def bounded(raw, start, end):
    part = raw[start:end]
    return start+len(part)-len(part.lstrip()), start+len(part.rstrip().rstrip(';').rstrip())


def collect(block, message, context, qualifiers):
    raw, kind = block['text'], block['kind']
    location = Location(block)
    if kind in ('table_row', 'table_header'):
        if kind == 'table_row' and not block['warnings']:
            item = (proposal('table_record', 'column_meaning', 'unit_and_scope', header=block['parent'])
                    if context != 'draft_or_example' else report(raw, None, context))
            evidence(item, block, location, 0, len(raw))
            yield item
        return
    if kind in ('message', 'quotation', 'table_divider', 'opaque', 'article', 'chapter', 'section'):
        return
    if kind == 'heading' and not (message or DRAFT_START.match(View(raw).text.lstrip('# '))):
        return
    for a, b in fragments(raw):
        start, end = bounded(raw, a, b)
        if start >= end:
            continue
        view = View(raw[start:end])
        offset = len(PREFIX.match(view.text)[0]) if PREFIX.match(view.text) else 0
        text = view.text[offset:]
        if block.get('semantic_qualifier_for') and QUALIFIER_ONLY.match(text):
            continue
        changes = list(quantities(view, offset))
        # Qualifications that are part of the same fragment are not separate assertions.
        exception = UNLESS.search(text)
        direct_text = text[:exception.start()].rstrip(' ,;:') if exception else text
        fallback = FALLBACK.search(direct_text)
        tail = direct_text[fallback.end():].strip() if fallback else None
        if fallback:
            direct_text = direct_text[:fallback.start()].rstrip()
        tied = qualifiers if b == len(raw) else []
        items = list(classify(direct_text, kind, message, context, tied or bool(exception or fallback), bool(changes)))
        if exception and items and items[0]['kind'] == 'rule' and not condition(direct_text):
            items = []
        law = condition(direct_text)
        for item in items:
            if law:
                scope = {k:v for k,v in law.items() if k != 'effect'}
                if options := alternatives(scope['text']):
                    scope.update(join='any', alternatives=options)
                item['conditions'] = [scope]
                if law['mode'] == 'if_then' and not law.get('effect'):
                    item['missing'].append('condition_effect_boundary')
                if law.get('effect'):
                    item['effect'] = law['effect']
            if tail:
                item['fallback'] = tail.rstrip('.;:')
                if not law:
                    item['missing'].append('condition_effect_boundary')
            if tied:
                item['qualifier_blocks'] = tied
                item['missing'].append('qualified_scope')
            if exception:
                item['missing'].append('exception_scope')
            if changes:
                # A token after 'unless' belongs to the exception, not to the main assertion.
                bound = view.offsets(0, offset+len(direct_text))[1]
                main = [q for q in changes if q['end'] <= bound]
                if main:
                    item['quantities'] = main
            if not (item['kind'] == 'claim' or context == 'draft_or_example'):
                due, ambiguous = timing(direct_text)
                if ambiguous:
                    item['missing'].append('ambiguous_deadline')
                if due:
                    item['deadline'] = due
                    if due['unit'] == 'day' and due['calendar'] == 'unknown':
                        item['missing'].append('calendar_definition')
                    if 'trigger' not in due:
                        item['missing'].append('trigger')
            evidence(item, block, location, start, end)
            yield item
        if exception and context != 'draft_or_example' and not any(c['kind'] == 'claim' for c in items):
            pos, _ = view.offsets(offset+exception.start(), offset+exception.end())
            item = proposal('exception', 'rule_scope', exception=text[exception.end():].strip(' ,;:.'),
                            _governed=items[0] if len(items) == 1 else None)
            evidence(item, block, location, start+pos, end)
            yield item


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
            or not label[0].isalpha() or label.endswith(('.', ':', '?', '!')) or unsafe_observation(label)):
        return None
    return proposal('labelled_integer', 'meaning', 'unit_and_scope', label=prior['id'])


def contexts(blocks):
    """Explicit marks are scoped to the document banner, the outline node, or a local heading."""
    prior = None
    root_draft, local_page = False, None
    structural = {}
    active, links = {}, {}
    for i, block in enumerate(blocks):
        kind, key = block['kind'], block['id']
        text = View(block['text']).text if kind not in ('quotation', 'opaque', 'message') else ''
        text = FRAME.sub('', PREFIX.sub('', text)).strip('# ')
        mail = block.get('message')
        page = block['spans'][0]['page']
        banner = DRAFT_HEADER.fullmatch(text)
        if i == 0 and banner and not mail:
            root_draft = True
        if kind == 'message' or re.fullmatch(r'(?:bản chính thức|bản đã ký|final version|signed version):?', text, re.I):
            root_draft, local_page = False, None
            structural.clear()
        if kind in ('article', 'chapter', 'section', 'heading'):
            local_page = page if kind == 'heading' and DRAFT_START.match(text) else None
        elif not mail and kind == 'paragraph' and banner and not root_draft:
            local_page = page
        inherit = structural.get(block['parent'], False)
        structural[key] = inherit or (kind in ('article', 'chapter', 'section') and bool(DRAFT_START.match(text)))
        draft = root_draft or local_page == page or structural[key]
        active[key] = 'draft_or_example' if draft else 'direct'
        if (prior and kind in ('paragraph', 'item', 'point') and DEPENDENT.match(text)
                and prior['kind'] in ('paragraph', 'statement', 'clause', 'point', 'item')
                and prior['parent'] == block['parent'] and prior.get('message') == mail):
            links.setdefault(prior['id'], []).append(key)
            block['semantic_qualifier_for'] = prior['id']
        prior = block
    return active, links


def annotate(blocks: list[dict]) -> None:
    messages = {b['id']: b for b in blocks if b['kind'] == 'message'}
    body, qualifiers = contexts(blocks)
    lists = {}
    by_id = {b['id']: b for b in blocks}
    for j, block in enumerate(blocks):
        message = messages.get(block.get('message'))
        context = body[block['id']]
        if message:
            subject = REPLY.sub('', normalized(message['headers'].get('subject', '')))
            if DRAFT.search(subject):
                context = 'draft_or_example'
            elif context != 'draft_or_example' and REPORT_SUBJECT.match(subject):
                context = 'reported'
        parent = lists.get(block['parent']) if block['kind'] in ('point', 'item') else None
        if parent:
            item = proposal('condition_item', 'predicate_mapping', governor=parent['id'])
            evidence(item, block, Location(block), 0, len(block['text']))
            items = [item]
        else:
            items = list(collect(block, message, context, qualifiers.get(block['id'], [])))
        if not items and j and context == 'direct' and (pair := labelled_integer(block, blocks[j-1])):
            evidence(pair, block, Location(block), 0, len(block['text']))
            items.append(pair)
        if not items:
            continue
        block['candidates'] = items
        for i, item in enumerate(items, 1):
            item['id'] = f"{block['id']}#{i}"
            item.setdefault('context', 'direct' if item['kind'] in ('approval', 'correction') else context)
            if item['kind'] == 'table_record':
                header = by_id[item['header']]
                if restricted := [col for col in header['columns'] if unsafe_observation(col)]:
                    item['qualified_columns'] = restricted
            if message:
                item['message'] = message['id']
                item['missing'].append('sender_identity')
            if target := item.pop('_governed', None):
                item['governor'] = target['id']
            if parent:
                parent['condition_items'].append(item['id'])
            if item['kind'] in ('obligation', 'permission', 'rule', 'prohibition'):
                cue = item.get('quote', block['text'])
                if LIST.search(cue) and cue.rstrip().endswith(':'):
                    item['condition_join'] = 'any' if ANY.search(cue) else 'all' if ALL.search(cue) else 'unknown'
                    item['condition_items'] = []
                    lists[block['id']] = item
        if block['kind'] != 'table_row':
            measurements = list(quantities(View(block['text'])))
            if measurements:
                block['measurements'] = [{k:q[k] for k in ('raw', 'unit')} for q in measurements]
