"""Compare proposed acts with proposed authority evidence. No name match establishes identity or validity."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from freehand import document_review as review
from freehand.artifacts import normalized
from freehand.document_semantics import SIDE_OF_ROAD


def source(ir: dict) -> dict:
    return {k: ir[k] for k in ('doc', 'namespace', 'sha256', 'extractor')}


def period(sent: str | None, bounds: dict) -> str:
    if not sent:
        return 'missing_time'
    day = sent[:10]
    if bounds['start'] and day < bounds['start']:
        return 'not_started'
    if bounds['end'] and day > bounds['end']:
        return 'expired'
    if not (bounds['start'] and bounds['end']):
        return 'open_or_missing_dates'
    if day in bounds.values():
        return 'boundary_date'
    return 'inside_dates'


class Authority:
    def __init__(self, rules):
        self.holders = defaultdict(list)
        self.grants = defaultdict(list)
        self.conditions = defaultdict(list)
        self.rules = defaultdict(list)
        self.revisions = []
        self.revocations = defaultdict(list)
        self.channels = []
        for block in rules['blocks']:
            # Quoted, reported or emailed appointments need separate review, not direct authority credit.
            if 'message' in block:
                continue
            for c in block.get('candidates', []):
                if c['kind'] in ('correction', 'revocation'):
                    self.revisions.append(c['id'])
                if block['warnings'] or c.get('context') != 'direct':
                    continue
                if c['kind'] == 'revocation' and (notice := review.revoked(c.get('quote', block['text']))):
                    who, scope, day = notice
                    self.revocations[who, scope].append((c['id'], day))
                if c.get('relation') == 'represents':
                    self.holders[normalized(c['target'])].append(c)
                if c['kind'] == 'authority_rule':
                    for act in c['actions']:
                        self.rules[act].append(c)
                if c['kind'] == 'rule':
                    for act in c['actions']:
                        self.conditions[act].append(dict(evidence=c['id'], clause=block.get('label')))
                if c['kind'] == 'email_domains':
                    self.channels.append(c)
                if c['kind'] == 'authorization':
                    self.grants[normalized(c['subject'])].append(c)

    def channel(self, sender: dict) -> dict | None:
        # A listed domain is neither sender authentication nor evidence of delegated powers.
        if len(self.channels) != 1 or not sender.get('address'):
            return None
        rule, = self.channels
        domain = sender['address'].rsplit('@', 1)[1].lower()
        return dict(evidence=rule['id'], domain=domain, listed=domain in rule['domains'])

    def compare(self, act: str, sender: dict) -> dict:
        name = normalized(sender.get('name', ''))
        flags, rules, grants = [], [], []
        for rule in self.rules.get(act, []):
            matches = []
            complete = bool(rule['roles'])
            for role in rule['roles']:
                people = self.holders.get(normalized(role), [])
                if len(people) != 1:
                    complete = False
                    flags.append('ambiguous_holder' if people else 'missing_holder')
                for p in people:
                    matches.append(dict(evidence=p['id'], role=role, name=p['subject'],
                                        same_display_name=bool(name and normalized(p['subject']) == name)))
            rules.append(dict(evidence=rule['id'], exclusive=rule['exclusive'], holders=matches))
            if rule['exclusive'] and complete and name and not any(m['same_display_name'] for m in matches):
                flags.append('outside_named_roles')
        if len(rules) > 1:
            flags.append('multiple_rules')
        if not name:
            flags.append('unknown_sender')
        for grant in self.grants.get(name, []):
            timing = period(sender.get('sent'), grant['effective'])
            scope_match = act in grant['actions']
            notices = []
            if scope_match:
                for key, day in self.revocations.get((name, act), []):
                    relative = review.revocation_time(day, grant['effective']['start'], sender.get('sent'))
                    notices.append(dict(evidence=key, timing=relative))
                    flags.append('revocation_' + relative)
            grants.append(dict(evidence=grant['id'], actions=grant['actions'], scope_match=scope_match,
                               effective=grant['effective'], timing=timing, revocations=notices))
            if not scope_match:
                flags.append('scope_mismatch')
            elif timing != 'inside_dates':
                flags.append(timing)
        if not grants and not rules:
            flags.append('no_scope_evidence')
        if self.revisions:
            flags.append('review_corrections')
        return dict(action=act, flags=sorted(set(flags)), rules=rules, grants=grants,
                    review_rules=self.conditions.get(act, []))


def gaps(ir: dict) -> dict:
    missing = Counter()
    amendments = []
    declarations = []
    for block in ir['blocks']:
        for item in block.get('candidates', ()):
            missing.update(item['missing'])
            if item['kind'] in ('revocation', 'correction'):
                amendments.append(item['id'])
            if item.get('speech_act') == 'approval':
                declarations.append(item['id'])
    return dict(unresolved=dict(missing), amendments=amendments, reported_approvals=declarations,
                warnings=ir['summary']['warnings'], blank_pages=ir['summary']['blank_pages'],
                blocks_without_candidates=ir['summary']['blocks_without_candidates'])


def possible_row(change: dict, body: list[dict]) -> dict | None:
    new = change.get('replacement')
    if not new or not body:
        return None
    titles = [m[1] for b in body if (m := re.fullmatch(r'biên bản nghiệm thu khối lượng số (\d{1,9})',
                                                        normalized(b['text'])))]
    if titles != [change['record']]:
        return None
    headers = {b['id'] for b in body if b['kind'] == 'table_header' and not b['warnings'] and
               list(map(normalized, b['columns'])) == ['mã', 'nội dung', 'lý trình', 'đơn vị', 'khối lượng']}
    matches = []
    for b in body:
        if b['kind'] != 'table_row' or b['parent'] not in headers:
            continue
        if b['warnings']:
            return None
        code, description, segment, unit, amount = b['cells']
        if (normalized(segment) == new['segment'] and normalized(unit) == new['unit'] and
                SIDE_OF_ROAD.findall(normalized(description)) == [new['side']]):
            matches.append(dict(block=b['id'], code=code, raw=amount, unit=unit))
    return matches[0] if len(matches) == 1 else None


def audit(ir: dict, rules: dict, selected: dict | None = None) -> dict:
    if ir['namespace'] != rules['namespace'] or ir['doc'] == rules['doc']:
        raise ValueError('Use two distinct documents in the same namespace')
    authority = Authority(rules)
    messages, requests, bodies = {}, defaultdict(list), defaultdict(list)
    for block in ir['blocks']:
        if block['kind'] == 'message':
            messages[block['id']] = block
        elif 'message' in block:
            bodies[block['message']].append(block)
        for c in block.get('candidates', []):
            if 'message' in c and c['kind'] == 'proposal' and c.get('context') == 'direct':
                requests[c['message']].append((block, c))
    headers = review.Headers(messages.values())
    approvals, corrections = [], []
    for block in ir['blocks'] if selected is None else [selected]:
        for c in block.get('candidates', []):
            if c['kind'] == 'correction' and c.get('context') == 'direct' and 'record' in c:
                header = messages[c['message']]
                hint = header.get('reply', {})
                original = bodies.get(hint.get('candidate'), [])
                corrections.append(dict(evidence=c['id'], header=header['id'], message=header['label'],
                                        page=c['page'], record=c['record'], quote=c.get('quote', block['text']),
                                        target_hint=hint,
                                        replacement=c['replacement'], possible_row=possible_row(c, original),
                                        missing=c['missing'], validity='undetermined'))
            if c['kind'] != 'approval' or c.get('context') != 'direct' or 'message' not in c:
                continue
            message = messages[c['message']]
            sender = message['headers']
            reply = message.get('reply', {})
            # Subject similarity is just a retrieval hint, never a premise about assent or acceptance.
            related = []
            for origin, p in requests.get(reply.get('candidate'), []):
                common = [action for action in c['actions'] if action in p['actions']]
                if not common:
                    continue
                parent = messages[p['message']]
                author = parent['headers']
                before, after = author.get('sent'), sender.get('sent')
                related.append(dict(evidence=p['id'], header=parent['id'], message=parent['label'],
                                    sender=author.get('name'), sent=before, warnings=parent['warnings'],
                                    quote=p.get('quote', origin['text']), validity='undetermined',
                                    earlier=before < after if before and after else None,
                                    channel=authority.channel(author),
                                    checks=[authority.compare(a, author) for a in common]))
            gaps_to_check = list(c['missing'])
            if not c['actions']:
                gaps_to_check.append('action_scope')
            if not sender.get('sent'):
                gaps_to_check.append('message_time')
            approvals.append(dict(evidence=c['id'], message=message['label'], sender=sender.get('name'),
                                  header=message['id'], sent=sender.get('sent'), warnings=message['warnings'],
                                  channel=authority.channel(sender),
                                  quote=c.get('quote', block['text']), reply_hint=reply, possible_proposals=related,
                                  checks=[authority.compare(a, sender) for a in c['actions']],
                                  missing=gaps_to_check, validity='undetermined'))
            for request in related:
                if any(x['action'] == 'unit_price' for x in request['checks']):
                    request['price_review'] = review.price_review(request, approvals[-1], messages, headers)
    result = dict(format='freehand.document-audit/1', published=False, evidence=source(ir), rules=source(rules),
                  corrections=corrections, evidence_gaps=gaps(ir), rule_gaps=gaps(rules), approvals=approvals)
    if selected:
        result['selected'] = selected
    return result
