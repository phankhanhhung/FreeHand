"""Phase 8.4: review and prove one agreement under a pinned contract profile."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

from freehand import artifacts, document_audit, document_focus, document_ir, knowledge, knowledge_impact

FORMAT = 'freehand.d1-effect/1'
D1 = '5af1a8427f9a02d2604897c33f0aeef170357c4b1b713c08d2fafd8212b8944f'
THRESHOLD = 300_000_000
SIDES = ('request', 'reply')
FIELDS = ('oppositeParties', 'emailTerms', 'emailChannel', 'replyAssent', 'minutesSame', 'minutesFinal',
          'minutesA', 'minutesB', 'increaseVnd', 'directorEmail', 'requestComplete', 'replyComplete')
QUESTIONS = ('requestAuthority', 'replyAuthority', 'emailRoute', 'minutesRoute', 'directorGate', 'effective')
ACTIONS = {'unit_price', 'quantity', 'extra_work', 'completion_date', 'extension'}


def window(value):
    """Earliest/latest minute allowed by the precision explicitly reviewed, on one common local clock."""
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?', value):
        raise ValueError('Use YYYY-MM-DD or YYYY-MM-DDTHH:MM on the same reviewed clock as the message')
    start = datetime.fromisoformat(value)
    return start, (start + timedelta(hours=23, minutes=59) if len(value) == 10 else start)


def on_or_after(event, boundary):
    if event is None or boundary is None:
        return None
    if event[0] >= boundary[1]:
        return True
    if event[1] < boundary[0]:
        return False
    return None


def before(event, boundary):
    after = on_or_after(event, boundary)
    return None if after is None else not after


def revocation(event, start, at):
    # The reviewer cites the specific grant/revocation relationship; a pre-grant notice cannot resolve it.
    if start is not None and at is not None and before(at, start) is True:
        return None
    if event and at and at[0] != at[1] and event[0].date() == at[0].date():
        return None
    if (after := on_or_after(event, at)) is False:
        return True
    if after is True and on_or_after(at, start) is True:
        return False
    return None


class Evidence:
    def __init__(self, irs):
        self.index = {ir['doc']: {b['id']: b for b in ir['blocks']} for ir in irs}

    def refs(self, raw):
        if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
            raise ValueError('Every reviewed input needs 1–8 source citations')
        found = []
        for ref in raw:
            knowledge.check_keys(ref, 'doc block quote')
            d, key, quote = (ref.get(k) for k in ('doc', 'block', 'quote'))
            if not all(isinstance(v, str) and v.strip() for v in (d, key, quote)) or len(quote) > 2_000:
                raise ValueError('Each citation needs a document, block and exact nonempty quote')
            b = self.index.get(d, {}).get(key)
            if b is None or b['text'].count(quote) != 1:
                raise ValueError('Citation must occur exactly once in its pinned block')
            start = b['text'].find(quote)
            if b['text'].find(quote, start + 1) != -1:
                raise ValueError('Citation is not unique in its block')
            if b['kind'] in ('quotation', 'opaque') or b['warnings']:
                raise ValueError('A quoted or structurally ambiguous block requires separate primary evidence')
            found.append(dict(ref, sha256=b['sha256'], spans=b['spans']))
        return found


class Model:
    def __init__(self, *, action='unit_price', d2=False):
        self.action, self.d2 = action, d2
        self.structured = False
        self.questions = QUESTIONS if not d2 else (*QUESTIONS[:4], 'projectScope', 'effective')
        self.types = {k: ('Int' if k == 'increaseVnd' else 'Bool') for k in (*FIELDS, *QUESTIONS)}
        if d2:
            self.types['projectScope'] = 'Bool'
        self.rules = []
        self.inputs = {}
        self.gaps = []

    def input(self, name, value, refs):
        if value is not None:
            self.inputs.setdefault(name, []).append(dict(value=value, evidence=refs))

    def law(self, label, field, result, condition):
        self.rules.append(['law ' + label, '  for every p: Agreement', '  given ' + condition,
                           f'  states p.{field} = {str(result).lower()}', ''])

    def gate(self, field, args, join='and', fail_extra=None):
        self.types[field] = 'Bool'
        self.law(field.capitalize()+'Pass', field, True, f' {join} '.join(f'p.{x} = true' for x in args))
        op = 'or' if join == 'and' else 'and'
        fail = f' {op} '.join(f'p.{x} = false' for x in args)
        if fail_extra:
            fail = f'p.{fail_extra} = true and ' + fail
        self.law(field.capitalize()+'Fail', field, False, fail)

    def authority(self, side, event, grants, evidence, header_ref):
        if len(grants) > 4:
            raise ValueError('Review at most four possible authority paths per side in this profile')
        paths = []
        if not grants and not any(r['value'] is True for r in self.inputs.get(side+'Complete', [])):
            self.gaps.append(side + ': no reviewed authority path; verify identity, appointment/delegation and scope')
        for i, row in enumerate(grants, 1):
            knowledge.check_keys(row, 'identity recognized scopes start until open_end revocations revocations_complete '
                                      'evidence')
            refs = evidence.refs(row.get('evidence'))
            scopes = row.get('scopes')
            if scopes is not None and (not isinstance(scopes, list) or any(
                    not isinstance(s, str) or s not in ACTIONS for s in scopes)):
                raise ValueError('Unknown scope; reviewed scopes must be an array of supported acts')
            start, until = window(row.get('start')), window(row.get('until'))
            open_end = boolean(row, 'open_end')
            if (until and open_end is True) or (until and start and until[1] <= start[0]):
                raise ValueError('The reviewed grant has inconsistent temporal boundaries')
            temporal_refs = refs + [header_ref]
            revoked = []
            notices = knowledge.items(row, 'revocations')
            if len(notices) > 8:
                raise ValueError('At most eight reviewed revocation notices per path')
            for notice in notices:
                knowledge.check_keys(notice, 'at evidence')
                rev_refs = evidence.refs(notice.get('evidence'))
                temporal_refs += rev_refs
                revoked.append(revocation(event, start, window(notice.get('at'))))
            complete = boolean(row, 'revocations_complete')
            clear = False if False in revoked else True if complete is True and all(x is True for x in revoked) else None
            stem = side + str(i)
            for key, value, trail in (
                ('Identity', boolean(row, 'identity'), refs+[header_ref]),
                ('Recognized', boolean(row, 'recognized'), refs),
                ('Scope', self.action in scopes if scopes is not None else None, refs),
                ('Started', on_or_after(event, start), temporal_refs),
                ('NotExpired', True if open_end is True else before(event, until), temporal_refs),
                ('NotRevoked', clear, temporal_refs),
            ):
                self.types[stem+key] = 'Bool'
                self.input(stem+key, value, trail)
            self.gate(stem+'Eligible', [stem + x for x in ('Identity','Recognized','Scope','Started',
                                                          'NotExpired','NotRevoked')])
            paths.append(stem+'Eligible')
        if paths:
            self.gate(side+'Authority', paths, 'or', fail_extra=side+'Complete')
        else:
            self.law(side.capitalize()+'NoPath', side+'Authority', False, f'p.{side}Complete = true')

    def report(self, exe):
        email = ('requestAuthority', 'replyAuthority', 'oppositeParties', 'emailTerms', 'emailChannel', 'replyAssent')
        if self.structured:
            email += ('emailOrder',)
        self.gate('emailRoute', email)
        if not self.structured:
            self.gate('minutesRoute', ('minutesSame', 'minutesFinal', 'minutesA', 'minutesB'))
        self.gate('aFormWorks', ('emailRoute','minutesRoute'), 'or')
        if self.d2:
            self.gate('effective', ('aFormWorks', 'projectScope'))
        else:
            self.law('BelowOrAtLimit', 'directorGate', True, f'p.increaseVnd <= {THRESHOLD}')
            for label, b in [('DirectorApproved', True), ('DirectorDidNotApprove', False)]:
                self.law(label, 'directorGate', b,
                         f'p.increaseVnd > {THRESHOLD} and p.directorEmail = {str(b).lower()}')
            self.gate('effective', ('aFormWorks','directorGate'))
        bad = {k: v for k, v in self.inputs.items() if len({r['value'] for r in v}) > 1}
        if bad:
            return dict(status='inconsistent', conflicts=bad, results={})
        lines = ['module effectiveness', '', 'concept Agreement']
        lines += [f'  has {k}: {t} fixed' for k, t in sorted(self.types.items())] + ['']
        for rule in self.rules:
            lines.extend(rule)
        lines += ['scenario Review', '  let p: Agreement']
        trail = {}
        for i, (key, items) in enumerate(sorted(self.inputs.items()), 1):
            lines.append(f"  given p.{key} = {str(items[0]['value']).lower()}")
            trail[f'effectiveness/Review/g{i}'] = dict(input=key, observations=items)
        lines += ['  ask p.'+q for q in self.questions]
        text = '\n'.join(lines)+'\n'
        with tempfile.TemporaryDirectory() as root:
            cwd = Path(root)
            (cwd/'effectiveness.k').write_text(text, encoding='utf-8')
            invoke = knowledge_impact.invoke
            invoke(exe, cwd, 'check', 'effectiveness.k')
            raw = invoke(exe, cwd, 'ask', 'effectiveness.k', '-s', 'Review', '--json', '--no-retry', trust=True)
        results, decoder = {}, json.JSONDecoder()
        while raw := raw.lstrip():
            r, end = decoder.raw_decode(raw)
            raw = raw[end:]
            if r.get('scenario') != 'effectiveness/Review' or r.get('target') in results:
                raise ValueError('Unexpected kf result')
            results[r['target']] = r
        if results.keys() != {'p.'+q for q in self.questions}:
            raise ValueError('kf did not return all expected findings')
        last = results['p.effective']
        v = last.get('value', {}) or {}
        status = ('effective_under_reviewed_inputs' if v.get('value') is True else 'not_effective_under_reviewed_inputs'
                  ) if last.get('logical') == 'proven' and last.get('execution') == 'completed' else 'undetermined'
        return dict(status=status, results=results, input_provenance=trail, model=text, review_gaps=self.gaps)


def boolean(row, key):
    v = row.get(key)
    if v is not None and type(v) is not bool:
        raise ValueError(f'{key}: expected true, false, or null')
    return v


def read_ir(file, path, doc, namespace):
    with artifacts.open_index(file) as (db, sha, _):
        return document_ir.validate(db, document_ir.identity(doc, namespace, sha), path)


def execute(args):
    letters = read_ir(args.file, args.ir, args.doc, args.namespace)
    rules = read_ir(args.rules, args.rules_ir, args.rules_doc, args.namespace)
    from freehand import document_effect_review

    scope = args.profile
    if rules['sha256'] != (document_effect_review.D2 if scope == 'd2' else D1):
        raise ValueError('This reviewed policy profile covers only the pinned '+scope.split('-')[0].upper()+' contract')
    extra = (args.support, args.support_ir, args.support_doc)
    irs = [letters, rules]
    if any(extra):
        if not all(extra):
            raise ValueError('Supply --support, --support-ir and --support-doc together')
        irs.append(read_ir(*extra, args.namespace))
    if len({ir['doc'] for ir in irs}) != len(irs):
        raise ValueError('Expected distinct document IDs')
    if scope != 'd1':
        return document_effect_review.execute(args, letters, rules, irs)
    if args.request_line or args.act != 'unit_price':
        raise ValueError('Explicit request or another action needs a structured profile')
    selected = document_ir.locate(letters, args.line)['block']
    rows = document_focus.pair(document_audit.audit(letters, rules, selected))
    policy = {b['label']: dict(doc=rules['doc'], block=b['id'], quote=b['text'], spans=b['spans'])
              for b in rules['blocks'] if b.get('label') in ('1.4','1.5','2.1','2.2') and b['kind']=='clause'}
    binding = dict(profile=FORMAT, sources={ir['doc']: document_ir.fingerprint(ir) for ir in irs},
                   pair={s: rows[s]['evidence'] for s in SIDES})
    report = dict(format=FORMAT, binding=binding, policy=policy, published=False, model_calls=0,
                  textual_screen=rows['request']['price_review']['observations'],
                  selected={s: {k: rows[s][k] for k in ('message','evidence','header','sender','sent','quote','checks')}
                            for s in SIDES})
    model = Model()
    plan = dict(binding=binding)
    if args.plan:
        if not args.evaluate:
            raise ValueError('Use --evaluate only after reviewing each input and its cited scope')
        if not args.plan.is_file() or args.plan.stat().st_size > 200_000:
            raise ValueError('Expected a review plan under 200 KB')
        plan = knowledge.read_manifest(args.plan)
        knowledge.check_keys(plan, 'binding facts request reply')
        if plan.get('binding') != binding:
            raise ValueError('Review plan does not match the verified sources and selected pair')
    elif not args.evaluate:
        return dict(report, status='preview', template=dict(binding=binding, facts=[], request=[], reply=[]))
    evidence = Evidence(irs)
    facts = knowledge.items(plan, 'facts')
    if len(facts) > 30:
        raise ValueError('At most 30 reviewed assertions')
    for row in facts:
        knowledge.check_keys(row, 'input value evidence')
        key, v = row.get('input'), row.get('value')
        if key not in FIELDS or (key == 'increaseVnd' and (type(v) is not int or abs(v) >= 10**18)) or (
                key != 'increaseVnd' and type(v) is not bool):
            raise ValueError('Unsupported or ill-typed reviewed input')
        model.input(key, v, evidence.refs(row.get('evidence')))
    for side in SIDES:
        row = rows[side]
        header = evidence.index[letters['doc']][row['header']]
        ref = dict(doc=letters['doc'], block=row['header'], quote=header['text'], spans=header['spans'],
                   sha256=header['sha256'])
        grants = knowledge.items(plan, side)
        model.authority(side, window(row.get('sent')), grants, evidence, ref)
    return dict(report, **model.report(args.kf.absolute() if args.kf else knowledge_impact.LAUNCHER))


def run(args):
    try:
        if args.out and (args.out.exists() or args.out.is_symlink()):
            raise ValueError('Choose a new report file')
        result = execute(args)
        if args.out:
            document_ir.save(args.out, result)
            result = dict(out=str(args.out), status=result['status'], published=False)
    except (ValueError, OSError, OverflowError, RecursionError, sqlite3.Error) as exc:
        print(f'document effect: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def register(actions):
    p = actions.add_parser('effect', help='assess authority and agreement form under a pinned contract')
    p.set_defaults(func=run)
    p.add_argument('file', type=Path)
    p.add_argument('--namespace', default='default')
    p.add_argument('--profile', choices=('d1', 'd1-strict', 'd2'), default='d1')
    p.add_argument('--request-line', help='explicit request block for a separately reviewed email pair')
    p.add_argument('--act', choices=('unit_price','quantity'), default='unit_price')
    for field in ('doc','rules-doc','line'):
        p.add_argument('--'+field, required=True)
    for field in ('ir','rules','rules-ir'):
        p.add_argument('--'+field, type=Path, required=True)
    for field in ('kf','out','plan','support','support-ir'):
        p.add_argument('--'+field, type=Path)
    p.add_argument('--support-doc')
    p.add_argument('--evaluate', action='store_true', help='run K with explicitly reviewed inputs in memory')
