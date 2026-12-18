"""Textual payload only: no number locale, arithmetic, authority or calendar defaults."""
from __future__ import annotations

import re

from freehand.artifacts import normalized

NUMBER = r'[+−-]?[0-9]{1,18}(?:[.,][0-9]{1,9}){0,7}'
CURRENCY = r'(?:(?:nghìn|ngàn|triệu|tỷ|tỉ|million|billion) )?(?:đồng|vnđ|vnd|usd|eur|gbp)'
UNIT = (r'kilograms?|km|cm|mm|m[23²³]?|kg|tấn|lit(?:er|re)s?|lít|'
        r'cái|chiếc|bộ|đốt|suất|lượt|hồ sơ|mẫu|units?|items?|giờ|ngày|tuần|tháng|hours?|days?|weeks?|months?')
LETTERS_OR_SIGN = r'(?<![\w.,+−/\-])'
VALUE = re.compile(rf'{LETTERS_OR_SIGN}(?P<raw>{NUMBER})(?:\s*(?:đến|tới|to|[–—])\s*'
                   rf'(?P<upper>{NUMBER}))?\s*(?P<unit>{CURRENCY}(?:\s*/\s*(?:{UNIT}))?|{UNIT}|%)(?![\w/])', re.I)
COMPARISONS = {
    'vượt': 'greater_than', 'trên': 'greater_than', 'dưới': 'less_than', 'under': 'less_than',
    'hơn': 'greater_than', 'more than': 'greater_than', 'ít nhất': 'at_least', 'at least': 'at_least',
    'tối thiểu': 'at_least', 'không dưới': 'at_least', 'tối đa': 'at_most', 'không quá': 'at_most',
    'at most': 'at_most', 'up to': 'at_most', 'khoảng': 'approximate', 'about': 'approximate',
}
SYMBOLS = {'≤': 'at_most', '<=': 'at_most', '≥': 'at_least', '>=': 'at_least',
           '<': 'less_than', '>': 'greater_than', '~': 'approximate', '≈': 'approximate'}
SYMBOL_BOUND = re.compile(r'(<=|>=|[<>≤≥~≈])\s*$')
BOUND = re.compile(r'\b(' + '|'.join(COMPARISONS) + r')\s*$', re.I)
CORRECT = re.compile(r'\btừ\s+(.{1,88}?)\s+(?:sang|thành)\s+([^,;.!?]{1,100}(?:[.,][0-9][^,;.!?]{0,85})?)'
                     r'(?=\s*(?:[;.!?]|,\s|$))', re.I)
DEFINITION = re.compile(r'^(?:["“])?([^.:;“”"]{1,90}?)(?:["”])? (?:nghĩa là|được hiểu là|means|is defined as) '
                        r'(.{1,780})$', re.I)
FORMULA = re.compile(r'^(?P<lhs>[^:=<>!?]{1,180}?)\s*=\s*(?P<rhs>[^=]{1,2000})$', re.I)
ARITHMETIC = re.compile(r'[×÷−+]| (?:[*/-]|trừ|cộng|nhân|chia) |^(?:tổng|sum of)\b', re.I)
ROUND = re.compile(r'(?:,\s*)?(?:làm tròn (?:đến|tới)|rounded to) ([^,;]{1,100})$', re.I)
ONLY_ELIGIBLE = re.compile(r'^chỉ (?:có |những )?(.{1,220}?) mới (.{1,800})$', re.I)
NECESSARY = re.compile(r'\bchỉ\s+([^;?!]{1,240}?)\s+khi\b|\bonly (?:if|when)\b', re.I)
IF = re.compile(r'^(?:nếu|if|trong trường hợp) +', re.I)
THEN = re.compile(r'\s+(?:thì|then)\s+', re.I)
COMMA_EFFECT = re.compile(r',\s+(?=(?:[^,;]{1,90} )?(?:phải|được|sẽ|must|shall|may) )', re.I)
CONSTITUTIVE = re.compile(r'\b((?:có (?:hiệu lực|giá trị)|được (?:lập|xác lập|công nhận)) khi)\b', re.I)
QUALIFIED = re.compile(r'\b(?:với điều kiện(?: là)?|miễn(?: là)?|provided (?:that)?|subject to|'
                       r'contingent on|only if)\b',
                       re.I)
WHEN = re.compile(r'(?<!từ )\b(?:khi|when|if|nếu|trong trường hợp)\b', re.I)
UNLESS = re.compile(r'\b(?:(?<!khấu )trừ khi|trừ trường hợp|ngoại trừ|ngoại lệ|unless|except (?:when|if|for))\b', re.I)
FALLBACK = re.compile(r'[;,]\s*(?:nếu không|otherwise)\b\s*[,;:]?\s*', re.I)
ELSE = re.compile(r'^(?:nếu không|otherwise)\b\s*[,;:]?\s*', re.I)


def quantities(view, start=0, end=None):
    end = len(view.text) if end is None else end
    for m in VALUE.finditer(view.text, start, end):
        # '3 - 8 kg' is not a negative amount. Refuse suffix matches in ambiguous sign/range notation.
        trail = view.text[max(start, m.start()-10):m.start()]
        if re.search(r'(?:[+−-]\s+|[0-9]\s+[−–—-]\s*)$', trail):
            continue
        unit = normalized(m['unit']).replace('²', '2').replace('³', '3').replace(' /', '/').replace('/ ', '/')
        role = ('unit_price' if '/' in unit else 'money') if re.match(CURRENCY, unit, re.I) else (
            'rate' if unit == '%' else 'duration' if re.fullmatch(r'giờ|ngày|tuần|tháng|hours?|days?|weeks?|months?',
                                                                  unit) else 'quantity')
        a, b = view.offsets(*m.span())
        item = dict(raw=view.quote(*m.span('raw')), unit=unit, role=role, start=a, end=b)
        if m['upper']:
            item.update(upper=view.quote(*m.span('upper')), comparison='range')
        elif marker := SYMBOL_BOUND.search(view.text[max(start, m.start()-3):m.start()]):
            item['comparison'] = SYMBOLS[marker[1]]
        elif bound := BOUND.search(view.text[max(start, m.start()-40):m.start()]):
            item['comparison'] = COMPARISONS[normalized(bound[1])]
        yield item


def definition(text):
    if m := DEFINITION.fullmatch(text.rstrip('.')):
        return dict(term=m[1], meaning=m[2])
    return None


def formula(text):
    if m := FORMULA.fullmatch(text.rstrip('.')):
        rhs = m['rhs'].strip()
        rounding = ROUND.search(rhs)
        if rounding:
            rhs = rhs[:rounding.start()].strip()
        if not ARITHMETIC.search(rhs):
            return None
        record = dict(lhs=m['lhs'].strip(), expression=rhs)
        if rounding:
            record['rounding'] = rounding[1]
        return record
    return None


def amendment(text):
    # Do not parse a later date or two alternative replacements as the old/new pair.
    if re.search(r'\b(?:hoặc|or)\b', text, re.I):
        return None
    matches = list(CORRECT.finditer(text))
    if len(matches) == 1:
        m, = matches
        return dict(before=m[1].strip(), after=m[2].strip())
    return None


def alternatives(text):
    # These are literal branches, not a Boolean parse of the claims inside each branch.
    hits = list(re.finditer(r'(?:^|;?\s+(?:hoặc|or)\s+)\(([a-z])\)\s+', text, re.I))
    if len(hits) < 2 or [h[1].casefold() for h in hits] != [chr(97+i) for i in range(len(hits))]:
        return None
    return [text[h.end():hits[i+1].start() if i+1 < len(hits) else len(text)].strip(' ,;:.')
            for i, h in enumerate(hits)]


def condition(text):
    """Differentiate necessary guard from an if/then; do not invert 'only when'."""
    if ELSE.match(text):
        return dict(mode='fallback', text=text.rstrip('.;:'))
    if prefix := IF.match(text):
        hit = THEN.search(text, prefix.end())
        if not hit:
            commas = list(COMMA_EFFECT.finditer(text, prefix.end()))
            if len(commas) == 1:
                hit = commas[0]
            elif len(commas) > 1:
                # A comma after a coordinated list is needed; do not take the first item as the conclusion.
                names = ('chủ đầu tư ', 'nhà thầu ', 'bên a ', 'bên b ', 'cđt ', 'nt ', 'the owner ')
                named = [m for m in commas if text[m.end():].casefold().startswith(names)]
                if len(named) == 1:
                    hit = named[0]
        item = dict(mode='if_then', text=text[prefix.end():hit.start() if hit else len(text)].strip(' ,;:.'))
        if hit:
            item['effect'] = text[hit.end():].strip(' ,;:.')
        return item
    if m := ONLY_ELIGIBLE.fullmatch(text.rstrip('.')):
        return dict(mode='necessary', text=m[1].strip(), effect=m[2].strip())
    if m := NECESSARY.search(text):
        if m[1] and re.search(r'\b(?:có (?:hiệu lực|giá trị)|được|chấp thuận|chi trả|áp dụng|'
                               r'thanh toán|thi công|duyệt|trả|dùng|thực hiện)\b', m[1], re.I):
            return dict(mode='necessary', text=text[m.end():].strip(' ,;:.'), effect=text[:m.end(1)].strip(' ,;:.'))
        if not m[1]:
            return dict(mode='necessary', text=text[m.end():].strip(' ,;:.'), effect=text[:m.start()].strip(' ,;:.'))
    if m := CONSTITUTIVE.search(text):
        return dict(mode='constitutive', text=text[m.end():].strip(' ,;:.'), effect=text[:m.end()-4].strip(' ,;:.'))
    if m := QUALIFIED.search(text) or WHEN.search(text):
        return dict(mode='guard', text=text[m.end():].strip(' ,;:.'), effect=text[:m.start()].strip(' ,;:.'))
    return None
