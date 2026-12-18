"""Source observations, not identity facts. Match complete operands to manifest names, never inferred names."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import re
import unicodedata

from freehand.artifacts import normalized
from freehand.document_structure import FORWARD, MAIL

PARENS = re.compile(r'\(([^()\r\n]{2,120})\)')
PREFIX = re.compile(r'^(?:(?:\d+(?:\.\d+)*[.):]|\(?[a-zđ]\)|[•–*-])\s+)', re.I)
SCOPE = (r'(?:trong|tại) (?:phạm vi )?(?:hợp đồng|văn bản|quy chế|thỏa thuận|thoả thuận|phụ lục|'
         r'quy định|tài liệu|biên bản) này')
INTRO = re.compile(r'^(?:' + SCOPE + r'|theo (?:thỏa thuận|hợp đồng) này),?\s+', re.I)
END = re.compile(r'\s+' + SCOPE + r'$', re.I)
MARK = (r'(?:(?:sau đây |từ đây |dưới đây |còn |hay )?(?:được )?(?:gọi (?:tắt )?là|viết tắt(?: là)?|gọi tắt)|'
        r'(?:có )?tên (?:viết tắt|rút gọn|giao dịch|thường gọi)(?: là)?|được hiểu là|tên cũ(?: là)?|'
        r'trước đây (?:là|gọi là)|formerly(?: known as)?|also known as|aka|abbreviated as|'
        r'(?:hereinafter|hereafter)(?: referred to as| called| known as)?)')
MARKER = re.compile(r'^(' + MARK + r')(?:\s*:\s*|\s+)', re.I)
NAMED = re.compile(r'^([^:;()]{2,200}?)(?:,? )(' + MARK + r')(?:\s*:\s*|\s+)(.{2,124})$', re.I)
REVERSE = re.compile(r'^(?:thuật ngữ |tên gọi |cụm từ )?[“"‘\']([^”"’\']{2,110})[”"’\'] '
                     r'(?:là|(?:có )?nghĩa là|được hiểu là|(?:được )?dùng để chỉ|chỉ) ([^;()]{2,200})$', re.I)
PARTY_IS = re.compile(r'^([\w -]{2,65}) (?:là|được hiểu là) ([^;()]{2,200})$', re.I)
LETTERED = re.compile(r'bên [a-z0-9]', re.I)
OLD = re.compile(r'^(?:tên cũ|trước đây|formerly)', re.I)
ROLE = re.compile(r'(?:bên (?:[a-z0-9]|[\w-]+(?: [\w-]+){0,4})|(?:nhà|đơn vị|chủ|tổ chức|đối tác|người|tài trợ) '
                  r'[\w-]+(?: [\w-]+){0,4}|ban|hội đồng|tư vấn giám sát|CĐT|NT|TVGS|'
                  r'client|provider|supplier|contractor)', re.I)
UNSAFE_NAME = re.compile(r'\b(?:và|hoặc|hay là|trong|sẽ|có|phải|không|chưa|đã|là|thì|nếu|được|or|and)\b', re.I)
SHORT = re.compile(r'[^\W\d_][\w.\-]{1,18}')
PARTY_END = re.compile(r'[.;]\s+|,\s+(?=theo hợp đồng\b|do [^,;.]{1,70} thuê\b)', re.I)
LAYOUT = re.compile(r'(?:\([^()]{2,120}\)|Bên [A-Z])\s*[:–—-]$', re.I)
FIELD = re.compile(r'^((?:bên|chủ|nhà|tư vấn|đơn vị|tổ chức|đối tác|giám sát|bên thứ) [\w -]{1,70})\s*[:–—-] '
                   r'([^():;]{2,210})', re.I)
PERSON = re.compile(r'^(?:ông|bà|anh|chị|mr\.?|mrs\.?|ms\.?)\s+', re.I)
# A label on the left is context, but a branch, representative or department is a different subject.
WRONG_SUBJECT = re.compile(r'\b(?:chi nhánh|đại diện|phòng ban|giám đốc|công ty con|nhóm|văn phòng|quản lý của|'
                           r'ban điều hành|đối tác của|nhân viên)\b', re.I)
CONTEXT = re.compile(r'\b(?:ví dụ|giả sử|giả định|giả thiết|giả thuyết|dự thảo|chưa ký|đề xuất|dự kiến|'
                     r'đề nghị|có thể gọi|'
                     r'không nên|nếu|chẳng hạn|dự định|chưa xác nhận|draft|example|hypothetical|'
                     r'proposed|propose|if|hoặc|or)\b',
                     re.I)
DENIAL = re.compile(r'\b(?:đính chính|ghi (?:sai|nhầm)|sai sót|thu hồi|rút lại|hủy bỏ|huỷ bỏ|hủy tên|nhầm lẫn|'
                    r'không|chưa|chẳng|(?:ngừng|thôi) (?:dùng|gọi|sử dụng)|đã bỏ tên|'
                    r'hủy|huỷ|hết hiệu lực|sửa lại|đã thôi|never|not|no longer|revoked|withdrawn|correction)\b', re.I)
CODE = re.compile(r'\b(?:mã|ký hiệu|viết tắt của|mẫu đơn|số hiệu|mã số|đơn vị cân|'
                  r'trong ngoặc (?:là|chỉ) mã|số hợp đồng|chỉ tiêu|chỉ số|đơn vị (?:tính|đo)|đồng tiền|'
                  r'tiêu chuẩn|tỷ giá|mã định danh|mã chứng khoán|department code|currency)\b', re.I)
RESERVED = frozenset(('USD VND VNĐ EUR JPY GBP CNY AUD HKD SGD THB CAD KRW CHF ISO IEC TCVN QCVN VAT GTGT '
                      'KPI OKR ROI ROE ROA EBITDA GDP GST MST HĐ KG CM MM KM KWH QR PDF DOCX QMS').split())
ADDRESS = re.compile(r'(?<![\w.+-])[\w.+-]{1,64}@[\w.-]{1,190}\.\w{2,}(?!\w)')
HEADER = re.compile(r'^(?:from|to|cc|bcc|từ|đến|người gửi|người nhận)\s*:\s*', re.I)
CUE = re.compile(r'\b(?:đại diện|làm việc|nhân viên|công tác|[uủ]ỷ quyền|ủy quyền|employed by|represents|'
                 r'authorized by|works for)\b', re.I)
PAIR = re.compile(r'^([^:;()]{2,140}?) (?:là )?(đại diện(?: cho| của)?|nhân viên (?:của|tại)|công tác tại|'
                  r'làm việc (?:tại|cho)|represents|works for|(?:is )?employed by|(?:is )?authorized by|'
                  r'được (?:ủy|uỷ) quyền bởi|(?:ủy|uỷ) quyền cho) ([^;()]{2,180})$', re.I)
PARTICIPANT = re.compile(r'(?:^|[,:;]\s*)([^,;:()]{2,90}?)\s*\(đại diện(?: cho| của)? ([^,;()]{2,110})'
                         r'(?:,[^()]{1,100})?\)', re.I)
REP = re.compile(r'(?:^|[.;]\s+)Đại diện (?:của |cho )?([^:;()]{2,125}):\s*(?:ông |bà )?([^,;.:()]{2,100})', re.I)
QUALIFIER = re.compile(r'(?:có thẩm quyền|theo pháp luật|hợp pháp|(?:theo|được) (?:ủy|uỷ) quyền)'
                       r'(?: (?:của|cho) (.+))?', re.I)
DELEGATION = re.compile(r'^([^:;()]{2,130}?) được ([^;:,()]{2,180}) (?:ủy|uỷ) quyền(?: .*)?$', re.I)
NEGATIVE = re.compile(r'^([^,;:()]{2,180}) (?:không|chưa) (?:phải(?: là)?|còn là|là|được gọi (?:tắt )?là) '
                      r'([^;,.()]{2,180})$', re.I)
DENIED_NAME = re.compile(r'^(.{2,120}?) (?:không (?:còn )?(?:phải )?là (?:tên viết tắt|bí danh|tên gọi) của|'
                         r'is (?:not|no longer) (?:an? )?alias of) ([^;()]{2,200})$', re.I)
NAMING_NOUN = r'(?:tên gọi|tên viết tắt|cách gọi|bí danh|tên|vai trò)'
RETRACT = re.compile(r'^(?:đã |nay )?(?:rút lại|thu hồi|hủy(?: bỏ)?|huỷ(?: bỏ)?|'
                     r'(?:không (?:còn )?|ngừng |thôi )(?:sử dụng|dùng)) (?:' + NAMING_NOUN + r' )?(.{2,120}?)'
                     r'(?: (?:cho|của) (.{2,200}))?(?: nữa| kể từ .*)?$', re.I)
RETIRED = re.compile(r'^(?:' + NAMING_NOUN + r'|(?:the )?alias) (.{2,120}?) (?:đã )?(?:bị )?'
                     r'(?:rút lại|thu hồi|hủy bỏ|huỷ bỏ|hết hiệu lực|không còn (?:hiệu lực|được sử dụng)|'
                     r'(?:has been |is )(?:withdrawn|revoked))(?: .*)?$', re.I)
REPLACE = re.compile(r'^(?:đính chính|sửa lại|correction)\s*:\s*(?:thay|đổi) (.{2,115}?) (?:bằng|thành) (.{2,115})$',
                     re.I)
CORRECT = re.compile(r'^(?:đính chính|sửa lại|correction)\s*:\s*(?:viết |dùng )?(.{2,115}?) '
                     r'(là|phải là|is|thay cho|thay thế) (.{2,200})$', re.I)
CLAUSE = re.compile(r'(?<=[;.]) (?=[A-ZĐÀ-Ỹ])')
QUOTES = '“”‘’"\''


def clean(s: str) -> str:
    return PERSON.sub('', s.strip(' .;')).strip(' ' + QUOTES)


def variant_key(s: str) -> str:
    word = unicodedata.normalize('NFD', s.casefold().replace('đ', 'd'))
    plain = ''.join(c for c in word if not unicodedata.combining(c))
    plain = re.sub(r'\bco phan\b', 'cp', plain)
    return re.sub(r'\btrach nhiem huu han\b', 'tnhh', plain)


def valid_alias(alias: str) -> bool:
    return (2 <= len(alias) <= 120 and alias.isprintable() and any(c.isalpha() for c in alias)
            and not alias.startswith('@') and alias.upper() not in RESERVED)


def naming(alias: str, marker: str, *, boundary=False) -> str | None:
    if not valid_alias(alias) or UNSAFE_NAME.search(alias):
        return None
    if OLD.match(marker):
        return 'formerly_known_as'
    if ROLE.fullmatch(alias):
        if boundary or marker or alias.isupper() or LETTERED.fullmatch(alias):
            return 'has_role'
    elif marker or (alias.isupper() and SHORT.fullmatch(alias) and not any(c.isdigit() for c in alias)):
        return 'same_as'
    return None


@dataclass(frozen=True)
class Citation:
    page: int
    line: int
    start: int
    excerpt: str
    block_hash: str
    message: str | None = None


@dataclass
class Observation:
    subject: str
    target: str
    relation: str
    rule: str
    source: Citation
    owners: tuple = ()
    targets: tuple = ()
    issues: set[str] = field(default_factory=set)

    @property
    def entity(self):
        return self.owners[0] if len(self.owners) == 1 else None

    @property
    def eligible(self):
        return (self.entity is not None and not self.issues and self.relation in CANDIDATES and self.rule != 'field'
                and valid_alias(self.target) and self.entity not in self.targets)

    def mention(self):
        c = self.source
        return c.page, c.start, self.rule, c.excerpt, c.block_hash


CANDIDATES = frozenset(('has_role', 'same_as', 'formerly_known_as', 'contact', 'display_name', 'spelling_variant'))
BINDING = frozenset(('has_role', 'same_as', 'spelling_variant'))


def explicit_name(subject: str, marker: str, value: str) -> bool:
    # Without quotes, don't consume a descriptive predicate or the rest of the sentence as a name.
    if not value or not value[0].isupper():
        return False
    if ROLE.fullmatch(value):
        return True
    if 'tắt' in marker.casefold() and (value.isalpha() or normalized(subject).startswith(normalized(value) + ' ')):
        return True
    words = value.split()
    return (marker.isascii() and len(words) <= 5 and
            all(w[0].isupper() and re.fullmatch(r"[\w’'-]+", w) for w in words))


def definitions(text: str):
    """Complete clause patterns; a rejected prefix cannot fall back to matching a suffix of a longer name."""
    text = END.sub('', INTRO.sub('', text.strip(' .;')))
    if m := REVERSE.fullmatch(text):
        if rel := naming(m[1], 'explicit'):
            yield clean(m[2]), m[1], rel, 'definition'
    elif m := PARTY_IS.fullmatch(text):
        if m[1][0].isupper() and ROLE.fullmatch(m[1]) and naming(m[1], 'explicit'):
            yield clean(m[2]), m[1], 'has_role', 'definition'
    if m := NAMED.fullmatch(text):
        alias = m[3].strip(' ' + QUOTES)
        if (m[3] != alias or alias.isupper() or OLD.match(m[2]) or
                explicit_name(m[1], m[2], alias)):
            if rel := naming(alias, m[2]):
                yield clean(m[1]), alias, rel, 'definition'
    for m in PARENS.finditer(text):
        raw = m[1].strip()
        intro = MARKER.match(raw)
        marker = intro[1] if intro else ''
        alias = raw[intro.end() if intro else 0:].strip(' ' + QUOTES)
        left, right = text[:m.start()].rstrip(' ,'), text[m.end():].lstrip()
        boundary = right.startswith((':', '–', '—', '- '))
        label, colon, name = left.rpartition(':')
        if not (rel := naming(alias, marker, boundary=boundary or bool(colon))):
            continue
        if boundary and (not WRONG_SUBJECT.search(left) or normalized(left) == 'tổ chức đại diện'):
            party = PARTY_END.split(right[1:], maxsplit=1)[0]
            yield clean(party), alias, 'has_role', 'role'
            continue
        # A job or attendance note after a name is not a party designation. Without a naming marker,
        # require the field label itself (Nhà thầu: … (Nhà thầu)) or a short code at that boundary.
        starts_name = normalized(clean(name)).startswith(normalized(alias) + ' ')
        if (colon and not marker and not alias.isupper() and not starts_name
                and normalized(label.rstrip()) != normalized(alias) and not LETTERED.fullmatch(alias)):
            continue
        if not WRONG_SUBJECT.search(label):
            yield clean(name), alias, rel, 'definition'
    if (m := FIELD.match(text)) and ROLE.fullmatch(m[1]) and not UNSAFE_NAME.search(m[1]):
        # A party abbreviation does not erase the full role (e.g. Chủ đầu tư: Ban QLDA… (Ban)).
        note = PARENS.search(text)
        if note and (not naming(note[1], '') and not MARKER.match(note[1])
                     and normalized(note[1]) != normalized(m[1]) and not normalized(m[2]).startswith(
                         normalized(note[1]) + ' ')):
            return
        value = clean(PARTY_END.split(m[2], maxsplit=1)[0])
        yield value, m[1], 'has_role', 'field'


def links(text: str, principal: str | None = None):
    """Directed, non-transitive textual relationships, independently of K authority or legal effectiveness."""
    if not CUE.search(text):
        return
    for m in PARTICIPANT.finditer(text):
        yield clean(m[1]), clean(m[2]), 'represents', 'attendee'
    for m in REP.finditer(text):
        target = clean(m[1])
        if modifier := QUALIFIER.fullmatch(target):
            target = clean(modifier[1]) if modifier[1] else principal
            if target:
                yield clean(m[2]), target, 'represents', 'party_representative'
        else:
            yield clean(m[2]), target, 'represents', 'representative'
    text = text.rstrip(' .;')
    if m := DELEGATION.fullmatch(text):
        yield clean(m[1]), clean(m[2]), 'authorized_by', 'delegation'
    elif m := PAIR.fullmatch(text):
        source, cue, target = clean(m[1]), normalized(m[2]), clean(m[3])
        if normalized(source) in ('chỉ', 'do', 'mỗi', 'các', 'một', 'hai', 'người', 'the', 'a', 'only'):
            return
        if cue in ('ủy quyền cho', 'uỷ quyền cho'):
            target = re.split(r'\s+(?=để |duyệt |ký |phê duyệt |từ ngày )', target, 1, flags=re.I)[0]
            yield target, source, 'authorized_by', 'delegation'
        elif cue.endswith(('quyền bởi', 'authorized by')):
            yield source, target, 'authorized_by', 'delegation'
        elif cue.startswith(('đại diện', 'represents')):
            yield source, target, 'represents', 'representative'
        else:
            yield source, target, 'employed_by', 'employment'


def denials(text: str):
    text = text.rstrip(' .;')
    if m := DENIED_NAME.fullmatch(text):
        yield clean(m[2]), clean(m[1]), 'withdrawn', 'withdrawal'
    elif m := REPLACE.fullmatch(text):
        yield clean(m[2]), clean(m[1]), 'supersedes', 'correction'
    elif m := CORRECT.fullmatch(text):
        if normalized(m[2]).startswith('thay'):
            yield clean(m[1]), clean(m[3]), 'supersedes', 'correction'
        else:
            yield clean(m[3]), clean(m[1]), 'supersedes', 'correction'
    elif m := RETIRED.fullmatch(text):
        yield '', clean(m[1]), 'withdrawn', 'withdrawal'
    elif m := RETRACT.fullmatch(text):
        yield clean(m[2] or ''), clean(m[1]), 'withdrawn', 'withdrawal'
    elif m := NEGATIVE.fullmatch(INTRO.sub('', text)):
        yield clean(m[1]), clean(m[2]), 'different_from', 'denial'
    elif '(' in text and re.search(r'\b(?:rút lại|đính chính|thu hồi|hủy bỏ|ngừng dùng|thôi sử dụng)\b', text, re.I):
        for m in PARENS.finditer(text):
            yield '', clean(m[1]), 'withdrawn', 'withdrawal'


def contacts(text: str):
    for address in ADDRESS.finditer(text):
        before = text[max(0, address.start()-240):address.start()].rstrip()
        enclosed = before.endswith('<') and text[address.end():].startswith('>')
        if not enclosed and not before.endswith(('—', '–', '-')):
            continue
        label = re.split(r'[:,;>]', before[:-1])[-1]
        if name := clean(label):
            yield name, address[0], 'contact', 'contact'


class Variants:
    """Only exact transliterations, initials or a duplicated letter. A one-letter difference can be a real name."""
    def __init__(self, names):
        self.spellings = defaultdict(set)
        self.initials = defaultdict(set)
        self.starts = set()
        for name in names:
            words = name.split()
            if 2 <= len(words) <= 12 and all(w.isalpha() for w in words):
                self.starts.add(variant_key(words[0]))
                self.spellings[variant_key(name)].add(name)
                if len(words) >= 3:
                    self.initials[''.join(w[0] for w in words).upper()].add(name)

    @staticmethod
    def expand(text):
        text = re.sub(r'\bcổ phần\b', 'cp', normalized(text))
        return re.sub(r'\btrách nhiệm hữu hạn\b', 'tnhh', text)

    def find(self, text, names):
        # Do not invent candidates from substrings of email addresses, clauses or another party's full name.
        if len(text) > 240 or not re.fullmatch(r'[\w -]+', text):
            return
        if normalized(text) in names or not valid_alias(text):
            return
        if text in self.initials:
            for name in sorted(self.initials[text]):
                yield name, text, 'spelling_variant', 'initials'
        words = text.split()
        if not (2 <= len(words) <= 15 and variant_key(words[0]) in self.starts):
            return
        spelling = variant_key(text)
        for name in sorted(self.spellings.get(spelling, ())):
            # Missing all accents can be a transliteration; changing an accent can change a legal name.
            if self.expand(text) == self.expand(name) or self.expand(text).isascii():
                yield name, text, 'spelling_variant', 'spelling'
        if len(spelling) >= 13 and len(words) >= 3 and text[0].isupper():
            for match in re.finditer(r'([^\W\d_])\1', spelling):
                key = spelling[:match.start()] + spelling[match.start()+1:]
                for name in sorted(self.spellings.get(key, ())):
                    simple = self.expand(text)
                    if simple[:match.start()] + simple[match.start()+1:] == self.expand(name):
                        yield name, text, 'spelling_variant', 'one-typo'


def evidence_lines(index):
    message = None
    forwarded = draft = False
    for page, body in index.execute('SELECT page,text FROM pages ORDER BY page'):
        previous, pos = None, 0
        for n, raw in enumerate(body.splitlines(keepends=True), 1):
            start, pos = pos, pos + len(raw)
            line = ' '.join(unicodedata.normalize('NFC', raw).split())
            if marker := MAIL.fullmatch(line):
                message = marker[1]
                draft = forwarded = False
                previous = None
                continue
            if FORWARD.fullmatch(line):
                forwarded = True
            header, colon, value = line.partition(':')
            if normalized(line).strip(' :') in ('dự thảo', 'bản dự thảo', 'draft', 'ví dụ'):
                draft = True
            if colon and normalized(header) in ('subject', 'tiêu đề'):
                draft = draft or bool(CONTEXT.search(value))
                previous = None
                continue
            if draft or forwarded or not line or line.startswith(('>', '│')) or len(line) > 4096:
                previous = None
                continue
            if previous and len(line) <= 240 and not any(c in line for c in ':()<>|'):
                offset, head, first = previous
                yield page, n-1, offset, first + raw, head + ' ' + line, message, True
            previous = (start, line, raw) if len(line) <= 240 and LAYOUT.search(line) else None
            yield page, n, start, raw, line, message, False


def parse_line(line, names, variants, wrapped):
    # Only split at a clear new declaration. Do not detach e.g. a draft or a currency qualifier from a name.
    if not wrapped and not HEADER.match(line):
        parts = CLAUSE.split(PREFIX.sub('', line))
        if len(parts) > 1 and not CONTEXT.search(parts[0]) and not any(CODE.search(s) for s in parts):
            first = list(parse_clause(parts[0], names, variants, False))
            yield from first
            # Only the opening party field can supply an omitted principal in the immediately adjacent field.
            # Do not carry it across lines, clauses, message boundaries or ambiguous manifest spellings.
            holders = {s for s, _, rel, rule in first if rel == 'has_role' and rule in ('field', 'role')}
            owner = next(iter(holders)) if len(holders) == 1 else None
            if owner and len(names.get(normalized(owner), ())) != 1:
                owner = None
            yield from parse_clause(parts[1], names, variants, False, owner)
            for part in parts[2:]:
                yield from parse_clause(part, names, variants, False)
            return
    yield from parse_clause(line, names, variants, wrapped)


def parse_clause(line, names, variants, wrapped, principal=None):
    if line.endswith('?') or CONTEXT.search(ADDRESS.sub('', line) if '@' in line else line):
        return
    text = PREFIX.sub('', line)
    if DENIAL.search(ADDRESS.sub('', text) if '@' in text else text):
        yield from denials(text)
        return
    if '@' in text:
        for name, address, rel, rule in contacts(text):
            yield name, address, rel, rule
            if normalized(address) in names:
                yield address, name, 'display_name', 'display-name'
        if HEADER.match(text):
            return
    if not wrapped:
        for subject, target, relation, rule in links(text, principal):
            if not subject or not target:
                continue
            if (normalized(subject) in names or normalized(target) in names or
                    (subject[0].isupper() and target[0].isupper() and len(subject.split()) <= 10)):
                yield subject, target, relation, rule
    if CODE.search(text):
        return
    for subject, target, rel, rule in definitions(text):
        if not subject or not (2 <= len(subject) <= 200) or not valid_alias(target):
            continue
        if wrapped and rule not in ('role', 'field'):
            continue
        foreign = (subject[0].isupper() and re.fullmatch(r"[\w .&’'-]+", subject) and
                   (rule == 'role' or not UNSAFE_NAME.search(subject)))
        if normalized(subject) in names or foreign:
            yield subject, target, rel, rule
    if not wrapped:
        yield from variants.find(text.rstrip(' .;'), names)


class Analysis:
    def __init__(self, index, names, *, quote_at=None):
        variants = Variants(names)
        self.quote_allowed = False
        self.rows = []
        self.denied = defaultdict(set)
        self.withdrawn = set()
        self.addresses = defaultdict(set)
        self.people = defaultdict(set)
        self.by_alias = defaultdict(list)
        for page, n, start, raw, line, message, wrapped in evidence_lines(index):
            if quote_at == (page, n) and not wrapped:
                self.quote_allowed = not (message or CODE.search(line) or line.endswith('?'))
            seen = set()
            for subj, target, relation, rule in parse_line(line, names, variants, wrapped):
                a, b = normalized(subj), normalized(target)
                if (a, b, relation) in seen or not b or a == b:
                    continue
                seen.add((a, b, relation))
                at = max(0, line.find(target))
                quote = line[max(0, at-240):at+len(target)+240]
                source = Citation(page, n, start, quote, hashlib.sha256(raw.encode()).hexdigest(), message)
                row = Observation(subj, target, relation, rule, source,
                                  tuple(sorted(names.get(a, ()))), tuple(sorted(names.get(b, ()))))
                if relation in ('different_from', 'withdrawn') and a:
                    self.denied[b].add(a)
                    self.denied[a].add(b)
                elif relation in ('withdrawn', 'supersedes'):
                    # Do not assign the new holder automatically, even if the correction names a known entity.
                    self.withdrawn.add(b)
                elif relation == 'contact':
                    self.addresses[b].add(a)
                    self.people[a].add(b)
                self.rows.append(row)
                if relation in CANDIDATES:
                    self.by_alias[b].append(row)
        # Preserve a rival declaration even when its holder is absent from the registry. Do not keep unrelated
        # acronym-like parentheses from arbitrary prose as evidence just because they contain capitals.
        anchored = {alias for alias, rows in self.by_alias.items() if any(r.owners for r in rows)}
        self.rows = [r for r in self.rows if r.owners or r.rule not in ('definition', 'field') or r.targets
                     or normalized(r.target) in anchored]
        for row in self.rows:
            if not row.owners and row.subject:
                row.issues.add('unknown_subject')
            if len(row.owners) > 1:
                row.issues.add('ambiguous_subject')
            if len(row.targets) > 1:
                row.issues.add('ambiguous_target')
            if row.source.message and row.relation in BINDING:
                row.issues.add('message_scope')
            if row.relation in CANDIDATES:
                row.issues.update(self.guards(row.subject, row.target, row.owners, names))

    def guards(self, subject, target, owners, names):
        a, b = normalized(subject), normalized(target)
        if (b in self.withdrawn or a in self.denied.get(b, ()) or
                any(set(owners).intersection(names.get(x, ())) for x in self.denied.get(b, ()))):
            yield 'disputed'
        if not ('@' in subject or '@' in target):
            return
        if len(self.people.get(a, ())) > 1 or len(self.people.get(b, ())) > 1:
            yield 'multiple_mailboxes'
        if len(self.addresses.get(a, ())) > 1 or len(self.addresses.get(b, ())) > 1:
            yield 'shared_mailbox'

    def candidates(self):
        for row in self.rows:
            if row.eligible:
                yield row.entity, row.target, row.mention()
