"""Bounded source fragments with offsets in the indexed text, not in its normalized view."""
from __future__ import annotations

from bisect import bisect_right
import re
import unicodedata

BOUNDARY = re.compile(r'\s+(?=\S)')
ABBREVIATION = re.compile(r'(?<!\w)(?:mr|mrs|dr|ms|st|no|ts|ths|gs|tp|e\.g|i\.e|v\.v|[A-ZĐÀ-Ỹ])\.$', re.I)
DEPENDENT = re.compile(r'^(?:[,;:]\s*)?(?:với điều kiện|nhưng (?:chỉ|phải|cần|nếu|còn|không|chưa)|song chỉ|'
                       r'tuy nhiên|chỉ khi|trừ khi|ngoại trừ|riêng trường hợp|trừ trường hợp|nếu phải|'
                       r'(?:việc (?:đồng ý|chấp thuận)|chấp thuận này|quyết định này) chỉ có hiệu lực|'
                       r'nếu không\b|cho đến khi|subject to|provided that|but (?:only|not|must)|only if|unless|'
                       r'except (?:when|if|for)|otherwise|however|if required|if necessary|hoặc \([a-z]\)|'
                       r'or \([a-z]\))(?=\W|$)', re.I)
CLOSERS = {'(': ')', '[': ']', '{': '}', '“': '”', '«': '»', '‘': '’', '"': '"', "'": "'"}


class View:
    """NFC/single-space recognition text with a map back to exact source code points."""

    def __init__(self, raw: str):
        self.raw = raw
        self.positions = None
        if (raw == raw.strip() and unicodedata.is_normalized('NFC', raw)
                and not re.search(r'[^\S ]| {2}', raw)):
            self.text = raw
            return
        words, positions = [], []
        previous = None
        for match in re.finditer(r'\S+', raw):
            start, end = match.span()
            if previous is not None:
                positions.append((previous, start))
            word = match[0]
            nfc = unicodedata.normalize('NFC', word)
            words.append(nfc)
            if nfc == word:
                positions.extend((i, i+1) for i in range(start, end))
            else:
                pieces = list(re.finditer(r'.[\u0300-\u036f]*', word))
                normalized = [unicodedata.normalize('NFC', p[0]) for p in pieces]
                if ''.join(normalized) == nfc:
                    for p, n in zip(pieces, normalized):
                        positions.extend([(start+p.start(), start+p.end())] * len(n))
                else:
                    # For other scripts with contextual composition, do not invent an internal boundary.
                    positions.extend([(start, end)] * len(nfc))
            previous = end
        self.text = ' '.join(words)
        self.positions = positions

    def offsets(self, start: int, end: int) -> tuple[int, int]:
        if self.positions is None or start == end:
            return start, end
        return self.positions[start][0], self.positions[end-1][1]

    def quote(self, start: int, end: int) -> str:
        a, b = self.offsets(start, end)
        return self.raw[a:b]


class Location:
    def __init__(self, block: dict):
        self.lines = [(s['page'], i) for s in block['spans'] for i in range(s['start'], s['end'] + 1)]
        self.starts = [0] + [m.end() for m in re.finditer('\n', block['text'])]

    def point(self, offset: int) -> dict:
        i = bisect_right(self.starts, offset) - 1
        page, line = self.lines[i]
        return dict(page=page, line=line, column=offset-self.starts[i]+1)

    def range(self, start: int, end: int) -> dict:
        return dict(start=start, end=end, first=self.point(start), after=self.point(end))


def fragments(raw: str):
    """Split strong independent boundaries only. Keep dependent tails and nested quotations together."""
    stack, start = [], 0
    # Scan from the last space instead of searching from the start for each delimiter.
    last = 0
    for gap in BOUNDARY.finditer(raw):
        i, resume = gap.span()
        for j in range(last, i):
            ch = raw[j]
            if ch in ("'", '’') and j and j+1 < len(raw) and raw[j-1].isalnum() and raw[j+1].isalnum():
                continue
            if stack and ch == stack[-1]:
                stack.pop()
            elif ch in CLOSERS and (not stack or stack[-1] in (')', ']', '}')):
                stack.append(CLOSERS[ch])
        last = resume
        if stack or not i or raw[i-1] not in '.!?;':
            continue
        if raw[i-1] == '.' and (ABBREVIATION.search(raw[max(start, i-12):i]) or
                                 re.fullmatch(r'\s*\d+(?:\.\d+)*\.', raw[start:i])):
            continue
        if DEPENDENT.match(raw[resume:resume+250]):
            continue
        if raw[i-1] != ';' and not (raw[resume].isupper() or raw[resume].isdigit() or raw[resume] in '“"'):
            continue
        yield start, i
        start = resume
    if start < len(raw):
        yield start, len(raw)
