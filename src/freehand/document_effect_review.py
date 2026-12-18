"""Structured, source-bound review for the D1 and D2 effectiveness profiles."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import re

from freehand import document_audit, document_effect as old, document_focus, document_ir, knowledge, knowledge_impact
from freehand.artifacts import normalized

D2 = '8c74422fac4de0df24b69909be5396e5ca312220cb75b4cc31c2afa2411d90d8'
FORMAT = 'freehand.agreement-effect/2'
PROJECT = re.compile(r'\b(?:nhà |gói )?xưởng số (\d{1,3})\b', re.I)
ACT_LABELS = {'unit_price': ('đơn giá',), 'quantity': ('khối lượng', 'số lượng')}
TOKENS = {'grant': 'ủy quyền', 'revocation': 'thu hồi', 'signature': 'chữ ký'}


def id_token(value):
    return knowledge.text(value, 'instrument or record ID', r'[\w./-]{2,80}')


def ref_has(ref, value):
    return bool(re.search(r'(?<![\w./-])'+re.escape(str(value))+r'(?![\w/-]|\.\w)', ref, re.I))


def date_spellings(value):
    t = datetime.fromisoformat(value)
    vn = f'{t.day:02}/{t.month:02}/{t.year:04}'
    return (value, vn+' '+value[-5:]) if 'T' in value else (value, vn)


def has_date(text, value, role):
    if value is None:
        return True
    old.window(value)
    # A date mentioned elsewhere in the same quote does not establish its role as a boundary.
    cue = r'(?:từ|kể từ)' if role == 'start' else r'(?:đến|tới|trước|đến trước|tới trước)'
    slots = {s for s in re.findall(r'\b'+cue+r' (?:ngày )?(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?'
                                   r'|\d{2}/\d{2}/\d{4}(?: \d{2}:\d{2})?)(?![\w/])', text, re.I)}
    return len(slots) == 1 and slots.issubset(date_spellings(value))


def actor_text(text, name):
    return bool(re.search(r'(?<!\w)'+re.escape(normalized(name))+r'(?!\w)', normalized(text)))


class Bound:
    def __init__(self, irs):
        self.source = old.Evidence(irs)
        self.notes = []

    def linked(self, raw, id_, person, action, label, dates=()):
        refs = self.source.refs(raw)
        # Require one primary anchor with all identity tokens, not unrelated fragments concatenated together.
        anchor = [q['quote'] for q in refs if ref_has(q['quote'], id_) and actor_text(q['quote'], person)
                  and any(actor_text(q['quote'], a) for a in ACT_LABELS[action])
                  and actor_text(q['quote'], TOKENS[label])]
        dates_ok = any(all(has_date(q, d, k) for k,d in zip(('start','end'), dates)) for q in anchor)
        if not dates_ok:
            self.notes.append(f'{label}: {id_} lacks one source anchor with the reviewed link and dates')
            return None
        return refs


def holder_paths(rows, side, case, bound, model):
    if len(rows) > 4:
        raise ValueError('Review at most four authority paths per side')
    seen = set()
    result = []
    metadata = []
    event_actor = (case.get('sender') or '')
    event_role = case.get('named_role')
    for g in rows:
        knowledge.check_keys(g, 'instrument holder role act evidence recognized identity start until open_end '
                             'revocations revocations_complete')
        instrument = id_token(g.get('instrument'))
        person = knowledge.text(g.get('holder'), 'reviewed holder')
        role, act = g.get('role'), g.get('act')
        if role not in ('owner','contractor') or act not in ACT_LABELS:
            raise ValueError('Use owner or contractor and a supported act')
        identity, recognized = old.boolean(g,'identity'), old.boolean(g,'recognized')
        complete, open_end = old.boolean(g,'revocations_complete'), old.boolean(g,'open_end')
        dates = g.get('start'), g.get('until')
        if instrument.casefold() in seen:
            raise ValueError('Review each authority instrument only once per side')
        seen.add(instrument.casefold())
        refs = bound.linked(g.get('evidence'), instrument, person, act, 'grant', dates)
        if refs is None or normalized(person) != normalized(event_actor) or (model.d2 and event_role != role):
            bound.notes.append(f'{side}: authority path {instrument} is not linked to the selected holder and role')
            continue
        notices = []
        reviewed_notices = knowledge.items(g, 'revocations')
        if len(reviewed_notices) > 8:
            raise ValueError('At most eight reviewed revocations per path')
        for r in reviewed_notices:
            knowledge.check_keys(r, 'instrument holder act at evidence')
            if (r.get('instrument'),r.get('holder'),r.get('act')) != (instrument,person,act):
                bound.source.refs(r.get('evidence'))
                bound.notes.append(f'{side}: unmatched revocation; cannot close history of {instrument}')
                complete = None
                continue
            if bound.linked(r.get('evidence'), instrument, person, act, 'revocation', (r.get('at'),)) is None:
                complete = None
                continue
            notices.append(dict(at=r.get('at'), evidence=r['evidence']))
        result.append(dict(identity=identity, recognized=recognized, scopes=[act], start=dates[0], until=dates[1],
                           open_end=open_end, revocations_complete=complete, revocations=notices,
                           evidence=g['evidence']))
        metadata.append(dict(side=side, instrument=instrument, holder=person, role=role, act=act,
                             start=dates[0], until=dates[1], notices=notices))
    # Do not let a closure assertion turn an unlinked/ambiguous grant into negative evidence.
    if len(rows) != len(result):
        model.inputs.pop(side+'Complete', None)
    return result, metadata


def minutes(rows, bound, model, people):
    if len(rows) > 4:
        raise ValueError('Review at most four candidate minutes records')
    seen = set()
    fields = []
    unmatched = False
    for i, row in enumerate(rows, 1):
        knowledge.check_keys(row, 'record same final evidence signatures')
        record = id_token(row.get('record'))
        if record.casefold() in seen:
            raise ValueError('Duplicate reviewed minutes record')
        seen.add(record.casefold())
        refs = bound.source.refs(row.get('evidence'))
        stem = 'record'+str(i)
        attrs = [stem+s for s in ('Same','Final','Owner','Contractor')]
        model.types.update({k:'Bool' for k in attrs})
        if not any(ref_has(q['quote'],record) for q in refs):
            bound.notes.append(f'{record}: minutes ID not found in its cited record')
            continue
        model.input(attrs[0],old.boolean(row,'same'),refs)
        model.input(attrs[1],old.boolean(row,'final'),refs)
        signs = defaultdict(list)
        for sign in knowledge.items(row,'signatures'):
            knowledge.check_keys(sign,'record role signer authority evidence')
            role, signer = sign.get('role'), knowledge.text(sign.get('signer'),'reviewed signer')
            evidence = bound.source.refs(sign.get('evidence'))
            authority = old.boolean(sign,'authority')
            if role not in ('owner','contractor') or sign.get('record') != record or not any(
                    ref_has(q['quote'],record) and actor_text(q['quote'],signer)
                    and actor_text(q['quote'],TOKENS['signature']) for q in evidence):
                unmatched = True
                bound.notes.append(f'{record}: unlinked signer, role or record')
                continue
            if normalized(signer) != normalized(people.get(role,'')):
                unmatched = True
                bound.notes.append(f'{record}: signer not matched to the representative for {role}')
                continue
            signs[role].append((signer,authority,evidence))
        for k,role in zip(attrs[2:],('owner','contractor')):
            for _, authority, evidence in signs[role]:
                model.input(k,authority,evidence)
        candidate = stem+'Qualifies'
        model.gate(candidate, attrs)
        fields.append(candidate)
    if fields:
        model.gate('minutesRoute', fields, 'or', fail_extra='minutesComplete')
    else:
        model.law('MinutesNoReviewedRecord', 'minutesRoute', False, 'p.minutesComplete = true')
    if len(rows) != len(fields) or unmatched:
        model.inputs.pop('minutesComplete', None)


def locate(ir, line):
    node = document_ir.locate(ir,line)['block']
    if (node['kind'] not in document_focus.BODY or node['warnings'] or not node.get('message')):
        raise ValueError('Select an unambiguous body block in the correspondence')
    header, = [b for b in ir['blocks'] if b['id'] == node['message']]
    return dict(message=header['label'], block=node['id'], header=header['id'], sent=header['headers'].get('sent'),
                sender=header['headers'].get('name'), address=header['headers'].get('address'), quote=node['text'])


def header_ref(index, doc, row):
    if not row:
        return None
    h = index[doc][row['header']]
    return dict(doc=doc,block=h['id'],quote=h['text'],sha256=h['sha256'],spans=h['spans'])


def names(rules, d2):
    # This mapping is only for the already reviewed, hash-pinned contracts; it does not verify a signature.
    fields = {'1.1':'owner', '1.2':'contractor'}
    people = {}
    emails = {}
    for b in rules['blocks']:
        if b.get('label') not in fields or b['kind'] != 'clause':
            continue
        role = fields[b['label']]
        marker = (r'Đại diện có thẩm quyền:\s*' if d2 else r'Đại diện (?:Chủ đầu tư|Nhà thầu):\s*')
        m = re.search(marker+r'(?:ông|bà) ([^,.;]+)', b['text'])
        if m:
            people[role] = m[1]
        m = re.search(r'hộp thư ([^\s,;]+@[^\s,;]+)', b['text'])
        if m:
            emails[role] = m[1].rstrip('.')
    return people, emails


def execute(args, letters, rules, irs):
    d2 = args.profile == 'd2'
    model = old.Model(action=args.act, d2=d2)
    people, addresses = names(rules,d2)
    cases = {'reply':locate(letters,args.line)}
    if args.request_line:
        cases['request'] = locate(letters,args.request_line)
        if cases['reply']['header'] == cases['request']['header']:
            raise ValueError('An email route must use two distinct messages')
    elif not d2:
        pair = document_focus.pair(document_audit.audit(letters,rules, document_ir.locate(letters,args.line)['block']))
        for side,r in pair.items():
            cases[side] = locate(letters,r['evidence'].split('#')[0])
    for r in cases.values():
        r['named_role'] = next((role for role,name in people.items() if normalized(name)==normalized(r['sender'] or '')
                               and (not d2 or addresses.get(role)==r['address'])),None)
    clauses = ('1.1','1.2','1.4','1.5','2.1','2.2','3.3') if d2 else ('1.1','1.2','1.4','1.5','2.1','2.2')
    policy = {b['label']:dict(doc=rules['doc'],block=b['id'],quote=b['text'],spans=b['spans']) for b in rules['blocks']
              if b['kind']=='clause' and b.get('label') in clauses}
    binding = dict(profile=args.profile, action=args.act, sources={ir['doc']:document_ir.fingerprint(ir) for ir in irs},
                   selections={k:v['block'] for k,v in cases.items()})
    template = dict(binding=binding,facts=[],request=[],reply=[],minutes=[],projects=[])
    report = dict(format=FORMAT,binding=binding,policy=policy,selected=cases,template=template,
                  published=False,model_calls=0)
    if not args.evaluate:
        if args.plan:
            raise ValueError('Use --evaluate only after reviewing the linked evidence')
        return dict(report,status='preview')
    plan = template
    if args.plan:
        if not args.plan.is_file() or args.plan.stat().st_size > 200_000:
            raise ValueError('Expected a review plan under 200 KB')
        plan = knowledge.read_manifest(args.plan)
        knowledge.check_keys(plan,'binding facts request reply minutes projects')
        if plan.get('binding') != binding:
            raise ValueError('Review plan does not match this profile, action and verified sources')
    bound = Bound(irs)
    model.structured = True
    model.types.update(minutesComplete='Bool', emailOrder='Bool')
    parties = [c['named_role'] for c in cases.values()]
    if len(cases)==2:
        a,b = (cases[k].get('sent') for k in old.SIDES)
        order = a < b if a and b and a != b else None
        model.input('emailOrder',order,[header_ref(bound.source.index,letters['doc'],cases[k]) for k in old.SIDES])
    allowed = {'emailTerms','emailChannel','oppositeParties','replyAssent','requestComplete','replyComplete',
               'minutesComplete'} | (set() if d2 else {'increaseVnd','directorEmail'})
    facts = knowledge.items(plan,'facts')
    if len(facts) > 30:
        raise ValueError('At most 30 reviewed assertions')
    for row in facts:
        knowledge.check_keys(row,'input value evidence')
        k,v=row.get('input'),row.get('value')
        if (not isinstance(k,str) or k not in allowed
                or (k=='increaseVnd' and (type(v) is not int or abs(v)>=10**18))
                or (k!='increaseVnd' and type(v) is not bool)):
            raise ValueError('Unsupported or ill-typed reviewed input for this profile')
        refs=bound.source.refs(row.get('evidence'))
        if k == 'oppositeParties' and v is True and None not in parties and len(set(parties)) == 1:
            bound.notes.append('Selected headers point to the same named party; cannot bind oppositeParties')
            continue
        if len(cases)==2 or k not in {'emailTerms','emailChannel','oppositeParties','replyAssent'}:
            model.input(k,v,refs)
    projects=knowledge.items(plan,'projects')
    if len(projects)>8 or (projects and not d2):
        raise ValueError('Project-scope evidence belongs to D2, at most eight observations')
    for row in projects:
        knowledge.check_keys(row,'evidence')
        refs=bound.source.refs(row.get('evidence'))
        ids={int(m) for q in refs if q['doc']==letters['doc'] and q['block']==cases['reply']['block']
             for m in PROJECT.findall(q['quote'])}
        whole = {int(m) for m in PROJECT.findall(cases['reply']['quote'])}
        if len(ids)!=1 or whole != ids:
            bound.notes.append('D2: project reference absent or ambiguous in the selected passage')
            continue
        model.input('projectScope',ids=={2},refs)
    paths=[]
    for side in old.SIDES:
        case=cases.get(side) or {}
        ref=header_ref(bound.source.index,letters['doc'],case)
        grants,metadata=holder_paths(knowledge.items(plan,side),side,case,bound,model)
        paths.extend(metadata)
        model.authority(side,old.window(case.get('sent')),grants,bound.source,ref)
    minutes(knowledge.items(plan,'minutes'),bound,model,people)
    rule_provenance = {
        'authority': [policy[c] for c in ('1.1','1.2', '1.5' if d2 else '1.4') if c in policy],
        'forms': [policy[c] for c in ('2.1','2.2') if c in policy],
        ('projectScope' if d2 else 'directorGate'): policy['1.4' if d2 else '1.5'],
    }
    return dict(report, evidence_links=paths, link_gaps=bound.notes, rule_provenance=rule_provenance,
                **model.report(args.kf.absolute() if args.kf else knowledge_impact.LAUNCHER))
