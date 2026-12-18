"""Review inputs, no LLM or external provider, and check K on the authority/effectiveness counterfactuals."""
import json
import os

import pytest

from freehand import cli, document_effect as effect
from freehand.document_structure import digest
from test_document_review import MAIL, RULES

SCOPE = 'Đã đối chiếu căn cứ xác định người, phạm vi và thời điểm của quyền.'
FACTS = 'Biên bản kiểm tra riêng của mẫu thử, không phải bằng chứng D1.'
REV = 'Thông báo thu hồi được đối chiếu riêng.'


def row(quote, n):
    return {'doc': 'support', 'block': f'1:{n}', 'quote': quote}


def grant(**overrides):
    return dict({'identity': True, 'recognized': True, 'scopes': ['unit_price'], 'start': '2025-03-01',
                 'until': '2025-07-01', 'revocations_complete': True, 'evidence': [row(SCOPE, 1)]}, **overrides)


def vals(**kwargs):
    return [dict(input=k, value=v, evidence=[row(FACTS, 2)]) for k,v in kwargs.items()]


@pytest.fixture
def fixture(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path/'home'))
    monkeypatch.setattr(effect, 'D1', digest(RULES))

    def call(*a, error=None):
        rc = cli.main(['document', *map(str,a)])
        out, err = capsys.readouterr()
        if error:
            assert rc == 1 and error in err and not out, (out, err)
        else:
            assert rc == 0 and not err, (out, err)
            return json.loads(out)

    for doc, text in [('mail',MAIL), ('rules',RULES), ('support','\n'.join([SCOPE,FACTS,REV]))]:
        path = tmp_path/doc
        path.write_text(text, encoding='utf-8')
        call('extract', path, '--doc', doc, '--out', tmp_path/(doc+'.json'))
    opts = ['effect', tmp_path/'mail', '--doc','mail','--ir',tmp_path/'mail.json', '--rules',tmp_path/'rules',
            '--rules-doc','rules','--rules-ir',tmp_path/'rules.json','--line','1:16', '--support',tmp_path/'support',
            '--support-doc','support','--support-ir',tmp_path/'support.json']
    if kf := os.environ.get('FREEHAND_TEST_KF'):
        opts += ['--kf',kf]
    return call, opts


@pytest.mark.parametrize('day,result', [('2025-04-12', False),('2025-04-13', None),('2025-04-14', True),
                                        ('2025-04-13T07:00', False),('2025-04-13T09:00', True),
                                        ('2025-02-01', None)])
def test_same_day_and_pre_grant_dates_do_not_create_fictional_order(day,result):
    assert effect.revocation(effect.window('2025-04-13T08:30'), effect.window('2025-03-01'),
                             effect.window(day)) is result


def test_preview_conflict_and_source_checks(fixture,tmp_path,monkeypatch):
    call, opts = fixture
    monkeypatch.setattr(effect.knowledge_impact, 'invoke', lambda *a, **kw: pytest.fail('No K for invalid/conflicting inputs'))
    r = call(*opts)
    assert r['status']=='preview' and r['model_calls']==0
    plan = tmp_path/'plan'
    base = r['template']

    def send(data, *flags, error=None):
        plan.write_text(json.dumps(data), encoding='utf-8')
        return call(*opts, '--plan',plan,*flags,error=error)

    send(base, error='Use --evaluate')
    send(dict(base,binding={}), '--evaluate', error='does not match')
    altered = vals(directorEmail=True)
    altered[0]['evidence'][0]['quote']='fabricated'
    send(dict(base,facts=altered), '--evaluate', error='pinned block')
    r = send(dict(base,facts=vals(directorEmail=True)+vals(directorEmail=False)), '--evaluate')
    assert r['status']=='inconsistent' and len(r['conflicts']['directorEmail'])==2 and not r['results']


def value(report,key):
    item=report['results']['p.'+key]
    assert item['execution']=='completed'
    if item['logical']=='undetermined':
        return None
    assert item['logical']=='proven'
    assert isinstance(item['value']['value'],bool)
    return item['value']['value']


@pytest.mark.skipif(not os.getenv('FREEHAND_TEST_KF'),reason='requires real kf')
@pytest.mark.parametrize('change,authority,email,minutes,gate,final', [
    ('match',True,True,None,True,True),
    ('other_scope',False,False,None,True,None),
    ('later',False,False,None,True,None),
    ('expired',False,False,None,True,None),
    ('earlier_revocation',False,False,None,True,None),
    ('same_day_revocation',None,None,None,True,None),
    ('later_revocation',True,True,None,True,True),
    ('no_closed_world',None,None,None,True,None),
    ('multiple_paths',True,True,None,True,True),
    ('revocation_history_open',None,None,None,True,None),
    ('signed_minutes',False,False,True,True,True),
    ('missing_signature',False,False,None,True,None),
    ('unsigned_minutes',False,False,False,True,False),
    ('at_limit',True,True,None,True,True),
    ('above_open',True,True,None,None,None),
    ('above_approved',True,True,None,True,True),
    ('above_refused',True,True,None,False,False),
])
def test_three_gates_use_k_and_never_default_unknown_to_no(fixture,tmp_path,change,authority,email,minutes,gate,final):
    call, opts = fixture
    r=call(*opts)
    facts=dict(emailTerms=True,replyAssent=True,emailChannel=True,oppositeParties=True,
               increaseVnd=50_000_000,replyComplete=True)
    g=grant()
    if change in ('other_scope','no_closed_world','signed_minutes','missing_signature','unsigned_minutes','multiple_paths'):
        g['scopes']=['quantity']
    if change=='no_closed_world':
        del facts['replyComplete']
    if change=='later':
        g['start']='2025-04-14'
    if change=='expired':
        g['until']='2025-04-12'
    if change=='revocation_history_open':
        del g['revocations_complete']
    if change.endswith('revocation'):
        day={'earlier_revocation':'12','same_day_revocation':'13','later_revocation':'14'}[change]
        g['revocations']=[dict(at='2025-04-'+day,evidence=[row(REV,3)])]
    if change in ('signed_minutes','missing_signature','unsigned_minutes'):
        facts.update(minutesSame=True,minutesFinal=change!='unsigned_minutes',minutesA=True)
        if change!='missing_signature':
            facts['minutesB']=True
    if change.startswith('above') or change=='at_limit':
        facts['increaseVnd']=300_000_000+(change!='at_limit')
        if change!='above_open' and change!='at_limit':
            facts['directorEmail']=change=='above_approved'
    plan=dict(r['template'],facts=vals(**facts),request=[grant()],reply=[g]+([grant()] if change=='multiple_paths' else []))
    p=tmp_path/'review.json'
    p.write_text(json.dumps(plan),encoding='utf-8')
    out=call(*opts,'--plan',p,'--evaluate')
    assert [value(out,k) for k in ('replyAuthority','emailRoute','minutesRoute','directorGate','effective')]==[
        authority,email,minutes,gate,final]
    assert out['model_calls']==0 and out['published'] is False
    for k,item in out['results'].items():
        if k!='p.minutesRoute' and item['logical']=='proven':
            assert any(ref in out['input_provenance'] for ref in item['used_premises'])


def test_policy_refuses_wrong_contract(fixture,monkeypatch):
    call,opts=fixture
    monkeypatch.setattr(effect,'D1','0'*64)
    call(*opts,error='only the pinned D1 contract')
