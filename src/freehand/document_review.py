"""Cross-check source tokens and display headers, not prices owed or the legal identities of people."""
from __future__ import annotations

from collections import defaultdict
import re

from freehand.artifacts import normalized
from freehand.document_semantics import PLAIN_DATE, PREFIX, SEGMENT, SCOPES, period

# Compare the text of amounts. A single thousands/decimal mark need not have the same meaning in two sources.
NUMBER = r'(?<![\w.,+−/\-])([0-9]{1,15}(?:[.,][0-9]{1,6}){0,4})\s*'
MEASURES = r'(m[23²³]?|kg|tấn|cái|bộ|giờ|ngày)(?![\w/])'
AMOUNT = re.compile(NUMBER + r'(?:(đồng|vnd|vnđ)\s*/\s*)?' + MEASURES)
REVOKE = re.compile(r'thu hồi (?:ủy|uỷ) quyền (?:duyệt|phê duyệt) (' + '|'.join(map(re.escape, SCOPES)) +
                    r') (?:của|cho) (?:ông|bà) ([^,;:.()]{2,80}) (?:kể )?từ (?:ngày )?(' + PLAIN_DATE + r')\.?')


def revoked(text: str) -> tuple | None:
    text = PREFIX.sub('', normalized(text))
    if match := REVOKE.fullmatch(text):
        return match[2], SCOPES[match[1]], period(text)['start']
    return None


def revocation_time(day, start, sent):
    # A date-only notice cannot determine the order of events during the same day.
    if not day or not sent or not start:
        return 'uncertain'
    if day < start:
        return 'before_grant'
    if day == start:
        return 'uncertain'
    if day == sent[:10]:
        return 'same_day'
    return 'before_message' if day < sent[:10] else 'after_message'


class Headers:
    def __init__(self, messages):
        self.names = defaultdict(dict)
        self.addresses = defaultdict(dict)
        for m in messages:
            fields = m['headers']
            if fields.get('name') and fields.get('address'):
                name, address = normalized(fields['name']), normalized(fields['address'])
                self.names[name].setdefault(address, m['id'])
                self.addresses[address].setdefault(name, m['id'])

    def conflicts(self, *messages):
        flags, refs = set(), set()
        for message in messages:
            fields = message['headers']
            if not fields.get('name') or not fields.get('address'):
                flags.add('unknown_sender')
                continue
            if any(w.startswith('duplicate_') for w in message['warnings']):
                flags.add('duplicate_header')
            name, address = normalized(fields['name']), normalized(fields['address'])
            for alternatives, value, flag in ((self.names[name], address, 'multiple_mailboxes'),
                                               (self.addresses[address], name, 'shared_mailbox')):
                if len(alternatives) > 1:
                    flags.add(flag)
                    # One counterexample suffices. Avoid repeating an entire correspondence directory per row.
                    refs.add(next(v for k, v in alternatives.items() if k != value))
        return sorted(flags), sorted(refs)


def terms(quote: str) -> dict:
    prices, quantities = [], []
    text = normalized(quote)
    for match in AMOUNT.finditer(text):
        prefix = text[:match.start()].rstrip()
        if prefix and prefix[-1] in '−-+0123456789':
            continue
        raw, currency, unit = match.groups()
        unit = unit.replace('²', '2').replace('³', '3')
        (prices if currency else quantities).append(dict(raw=raw, unit=unit))
    return dict(prices=prices, quantities=quantities, segments=SEGMENT.findall(text))


def named_pair(first: dict, second: dict) -> bool | None:
    # This check is deliberately about the *two named roles*, not delegation or identity verification.
    if not first.get('sender') or not second.get('sender'):
        return None
    check, = (x for x in first['checks'] if x['action'] == 'unit_price')
    if len(check['rules']) != 1 or not check['rules'][0]['exclusive']:
        return None
    holders = check['rules'][0]['holders']
    if len(holders) != 2 or len({normalized(h['role']) for h in holders}) != 2:
        return None
    names = {normalized(h['name']) for h in holders}
    if len(names) != 2 or {'ambiguous_holder', 'missing_holder'} & set(check['flags']):
        return None
    return {normalized(first['sender']), normalized(second['sender'])} == names


def compare_terms(left, right, issues, label, key):
    for party, record in [('request', left), ('reply', right)]:
        if len(record[key]) != 1:
            issues.append(f'{party}_{label}_' + ('ambiguous' if record[key] else 'missing'))
    if len(left[key]) != 1 or len(right[key]) != 1:
        return None
    a, b = left[key][0], right[key][0]
    if a['unit'] != b['unit']:
        issues.append(label + '_units_differ')
    elif a['raw'] != b['raw']:
        issues.append(label + '_tokens_differ')
    return a == b


def price_review(request: dict, approval: dict, messages, headers: Headers) -> dict:
    issues, collisions = headers.conflicts(messages[request['header']], messages[approval['header']])
    facts = {'uniqueHeaderPairs': None if 'unknown_sender' in issues else not issues}
    left, right = terms(request['quote']), terms(approval['quote'])
    facts['explicitReply'] = approval['reply_hint']['via'] == 'in_reply_to'
    if not facts['explicitReply']:
        issues.append('subject_only')
    facts['ordered'] = request['earlier']
    if not request['earlier']:
        issues.append('reply_not_later' if request['earlier'] is False else 'unknown_order')
    channels = [request['channel'], approval['channel']]
    facts['listedDomains'] = all(c['listed'] for c in channels) if all(channels) else None
    if not facts['listedDomains']:
        issues.append('domain_not_listed' if all(channels) else 'unverified_domain_rule')
    facts['namedPair'] = named_pair(request, approval)
    if not facts['namedPair']:
        issues.append('not_named_counterparties' if facts['namedPair'] is False else 'unresolved_role_pair')
    facts['priceInBoth'] = len(left['prices']) == len(right['prices']) == 1
    facts['samePriceToken'] = compare_terms(left, right, issues, 'price', 'prices')
    facts['sameQuantityToken'] = compare_terms(left, right, issues, 'quantity', 'quantities')
    prices = right['prices'] + left['prices']
    quantities = left['quantities'] + right['quantities']
    facts['compatibleUnits'] = None
    if prices and quantities:
        facts['compatibleUnits'] = len({v['unit'] for v in prices + quantities}) == 1
        if not facts['compatibleUnits']:
            issues.append('incompatible_units')
    facts['sameSegment'] = None
    if len(left['segments']) == len(right['segments']) == 1:
        facts['sameSegment'] = left['segments'] == right['segments']
        if not facts['sameSegment']:
            issues.append('segments_differ')
    else:
        issues.append('unresolved_segment')
    return dict(request=left, reply=right, collisions=collisions, observations=facts, issues=issues)
