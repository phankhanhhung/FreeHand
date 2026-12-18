"""K-first price triage: model IO is scripted in tests, not a provider call."""
from __future__ import annotations

import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from freehand import cli, document_focus as f, document_ir, document_structure
from test_document_review import MAIL, RULES

GAP_MAIL = MAIL.replace('Đề nghị đơn giá 420.000 đồng/m3 cho', 'Đề nghị xem xét đơn giá cho', 1)
ADJACENT = 'Mức tôi xin áp dụng: 420.000 đồng/m3.'


def with_adjacent(text=ADJACENT):
    return GAP_MAIL.replace('=== Thư 2 ===', text+'\n=== Thư 2 ===')


@pytest.fixture
def build(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('FREEHAND_HOME', str(tmp_path/'home'))

    def run(*args, error=None):
        status = cli.main(['document', *map(str, args)])
        r, err = capsys.readouterr()
        if error:
            assert status == 1 and error in err and not r, (r, err)
            return None
        assert status == 0 and not err, (r, err)
        return json.loads(r)

    def make(mail=GAP_MAIL, rules=RULES, name='a'):
        folder = tmp_path/name
        folder.mkdir()
        for doc, text in [('letters', mail), ('contract', rules)]:
            (folder/doc).write_text(text, encoding='utf-8')
            run('extract', folder/doc, '--doc', doc, '--namespace', 'case', '--out', folder/(doc+'.json'))
        line, = [f'1:{i}' for i, s in enumerate(mail.splitlines(), 1) if s.startswith('Đồng ý')]
        return ['focus', folder/'letters', '--doc', 'letters', '--namespace', 'case', '--ir', folder/'letters.json',
                '--rules', folder/'contract', '--rules-doc', 'contract', '--rules-ir', folder/'contract.json',
                '--line', line]
    return run, make


@pytest.fixture
def scripted(monkeypatch):
    events = []

    def ask(exe, cwd, rows, tokens, target):
        (cwd/'screening.k').write_text(f.model(rows, tokens), encoding='utf-8')
        events.append(('kf', target, tuple(tokens)))
        out = dict(execution='completed', logical='undetermined', target=target)
        if target == 'pair.directMatch' or len(tokens) == 2:
            return dict(out, logical='proven', value=dict(value=target!='pair.directMatch'))
        return dict(out, missing=[dict(value_of=path) for path,s in f.INPUTS.items() if s not in tokens])
    monkeypatch.setattr(f, 'ask', ask)
    return events


def no_local(*a, **kw):
    pytest.fail('Model must not be contacted')


def test_requires_reviewed_screen_and_will_not_use_provider_configuration(build, monkeypatch, scripted):
    run, make = build
    monkeypatch.setenv('OPENAI_BASE_URL', 'https://example.test')
    monkeypatch.setattr(f, 'local', no_local)
    args = make()
    run(*args, '--question', 'same-price', error='--reviewed-screen')
    assert not scripted
    r = run(*args, '--question', 'same-price', '--reviewed-screen')
    assert r['status']=='input_needed' and r['local_calls']==0
    assert r['packet']['message']=='1' and r['packet']['input']=='pair.requestPrice'
    assert '420.000' not in json.dumps(r['packet']) and '@lan.test' not in json.dumps(r['packet'])
    assert scripted==[('kf','pair.samePriceToken',('reply',))]


def test_proven_false_stops_before_model_or_picking_source(build, monkeypatch, scripted):
    run, make = build
    monkeypatch.setattr(f, 'local', no_local)
    monkeypatch.setattr(f, 'excerpt', no_local)
    r = run(*make(), '--question', 'direct-match', '--reviewed-screen', '--local-port', 8888, '--model', 'local')
    assert r['status']=='answered' and r['initial']['value']['value'] is False
    assert r['local_calls']==0 and 'packet' not in r and len(scripted)==1


@pytest.mark.parametrize('status,logical,missing,expected', [
    ('timeout','undetermined',['pair.requestPrice'],'kf_not_completed'),
    ('solver_unknown','undetermined',['pair.requestPrice'],'kf_not_completed'),
    ('completed','inconsistent',['pair.requestPrice'],'review_kf_status'),
    ('completed','proven_by_default',['pair.requestPrice'],'review_kf_status'),
    ('completed','undefined',['pair.requestPrice'],'review_kf_status'),
    ('completed','undetermined',[],'not_one_input'),
    ('completed','undetermined',['pair.requestPrice','pair.replyPrice'],'not_one_input'),
    ('completed','undetermined',['pair.governingRule'],'unsupported_input'),
])
def test_other_solver_or_evidence_gaps_not_routed_to_model(status, logical, missing, expected):
    assert f.needed(dict(execution=status,logical=logical,target=f.QUESTIONS['same-price'],
                         missing=[dict(value_of=v) for v in missing]))==(expected,None)


def test_window_never_takes_prices_from_a_different_message_or_conflicting_values(build, scripted, monkeypatch):
    run, make = build
    monkeypatch.setattr(f, 'local', no_local)
    inside = with_adjacent('Mức tôi đề nghị: 410.000 đồng/m3 hoặc 420.000 đồng/m3.')
    r = run(*make(inside), '--question','same-price','--reviewed-screen','--local-port',8888,'--model','local')
    assert r['status']=='ambiguous_source' and r['local_calls']==0 and 'packet' not in r


@pytest.mark.parametrize('answer,expected', [
    ({'status':'not_stated'},'not_stated'),
    ({'status':'ambiguous'},'ambiguous'),
    ({'status':'found','block':'1:9','quote':ADJACENT},'proposal_only'),
    ({'status':'found','block':'1:17','quote':'420.000 đồng/m3'},'local_response_rejected'),
    ({'status':'found','block':'1:9','quote':'999.000 đồng/m3'},'local_response_rejected'),
    ({'status':'found','block':'1:9','quote':ADJACENT,'raw_k':'ignored'},'local_response_rejected'),
    ({'status':'not_stated','effective':True},'local_response_rejected'),
])
def test_model_never_supplies_a_fact_without_an_explicit_review(build, scripted, monkeypatch, answer, expected):
    run, make = build

    def model(port, name, packet):
        assert scripted==[('kf','pair.samePriceToken',('reply',))]
        assert port==8888 and name=='mock' and packet['message']=='1'
        scripted.append(('local', packet['input']))
        return answer, dict(prompt_tokens=100)

    monkeypatch.setattr(f, 'local', model)
    r = run(*make(with_adjacent()), '--question','same-price','--reviewed-screen','--local-port',8888,'--model','mock')
    assert r['local_calls']==1 and r['status']==expected and 'result' not in r
    assert r['initial']['logical']=='undetermined' and r['published'] is False and r['validity']=='undetermined'
    assert len(scripted)==2


@pytest.mark.parametrize('text,quote', [
    ('Tối đa 420.000 đồng/m3.', '420.000 đồng/m3'),
    ('Giá khoảng 420.000 đồng/m3.', '420.000 đồng/m3'),
    ('Giá từ 400.000 đến 420.000 đồng/m3.', '420.000 đồng/m3'),
    ('Giá −420.000 đồng/m3.', '420.000 đồng/m3'),
    ('420.000 đồng/m3; đúng là 420.000 đồng/m3.', '420.000 đồng/m3'),
])
def test_narrow_quote_cannot_hide_its_bound_or_sign(text,quote):
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE pages(page INTEGER, text TEXT)')
        db.execute('INSERT INTO pages VALUES(1,?)',(text,))
        ir=document_ir.build(db, document_ir.identity('probe','case',document_structure.digest(text)))
    packet=dict(input='pair.requestPrice',blocks=[dict(block='1:1',text=text)])
    with pytest.raises(ValueError, match='price token|not unique'):
        f.proposal(ir,packet,dict(status='found',block='1:1',quote=quote))


def test_http_client_pins_loopback_and_does_not_follow_redirect(tmp_path, monkeypatch):
    events=[]
    monkeypatch.setenv('HTTPS_PROXY','http://example.test:8000')

    class Fake:
        def __init__(self, host, port, *, timeout):
            events.append((host,port,timeout))

        def request(self, method, path, body, headers):
            events.append((method,path))
            msg=json.loads(body)
            assert 'tools' not in msg and 'authorization' not in {k.lower() for k in headers}
            data=json.loads(msg['messages'][1]['content'])
            assert not set(data)-{'anchor','anchor_quote','blocks'}

        def getresponse(self):
            return SimpleNamespace(status=302)

        def close(self):
            events.append('closed')

    monkeypatch.setattr(f.http.client,'HTTPConnection',Fake)
    with pytest.raises(ValueError,match='HTTP 200'):
        f.local(8888,'mock',dict(anchor='1:1',anchor_quote='q',blocks=[],source_sha256='x'))
    assert events==[('127.0.0.1',8888,35),('POST','/v1/chat/completions'),'closed']


def test_unavailable_model_remains_undetermined(build, scripted, monkeypatch):
    run, make = build

    def down(*args):
        raise ConnectionRefusedError()

    monkeypatch.setattr(f,'local',down)
    r=run(*make(),'--question','same-price','--reviewed-screen','--local-port',8888,'--model','mock')
    assert r['status']=='local_unavailable' and r['local_calls']==1 and 'result' not in r


def test_replay_rejects_changed_rule_edited_packet_and_unsupported_answer(build, scripted, monkeypatch, tmp_path):
    run, make=build
    local=['--local-port',8888,'--model','mock']
    args=['--question','same-price','--reviewed-screen']
    monkeypatch.setattr(f,'local',lambda *a: (dict(status='found',block='1:9',quote=ADJACENT),{}))
    live=make(with_adjacent())
    report=tmp_path/'one.json'
    run(*live,*args,*local,'--out',report)
    monkeypatch.setattr(f,'local',no_local)
    assert run(*live,*args,'--reviewed-proposal',report)['status']=='reviewed_replay'
    new=make(with_adjacent(),rules=RULES+'\nGhi chú mới.',name='b')
    run(*new,*args,'--reviewed-proposal',report,error='does not match')
    for field in ('packet','model_answer'):
        edit=tmp_path/(field+'.json')
        data=json.loads(report.read_text(encoding='utf-8'))
        data[field]={}
        edit.write_text(json.dumps(data),encoding='utf-8')
        run(*live,*args,'--reviewed-proposal',edit,error='does not match' if field=='packet' else 'verbatim')


@pytest.mark.skipif(not os.environ.get('FREEHAND_TEST_KF'), reason='needs local kf')
@pytest.mark.parametrize('raw,result', [('420.000',True),('418.000',False)])
def test_real_kf_finds_a_single_input_and_reasons_only_after_review(build, monkeypatch, tmp_path, raw, result):
    run, make=build
    text=ADJACENT.replace('420.000',raw)
    args=make(with_adjacent(text))+['--question','same-price','--reviewed-screen','--kf',os.environ['FREEHAND_TEST_KF']]
    report=tmp_path/'candidate.json'
    monkeypatch.setattr(f,'local',lambda *a: (dict(status='found',block='1:9',quote=text),{}))
    run(*args,'--local-port',8888,'--model','mock','--out',report)
    data=json.loads(report.read_text(encoding='utf-8'))
    assert data['initial']['logical']=='undetermined' and 'result' not in data
    assert [row['value_of'] for row in data['initial']['missing']]==['pair.requestPrice']
    monkeypatch.setattr(f,'local',no_local)
    checked=run(*args,'--reviewed-proposal',report)
    assert checked['status']=='reviewed_replay' and checked['local_calls']==0 and checked['validity']=='undetermined'
    assert checked['result']['value']['value'] is result and checked['result']['logical']=='proven'


def test_no_connection_resolution_for_a_proven_question(build, scripted, monkeypatch):
    from freehand import model_request
    monkeypatch.setattr(model_request, 'resolve', no_local)
    run, make = build
    r = run(*make(), '--question','direct-match','--reviewed-screen','--connection','session')
    assert r['status']=='answered' and 'connection' not in r and 'packet' not in r


@pytest.mark.parametrize('base', ['https://fake.example/v1', 'http://127.0.0.1:8976/v1'])
def test_source_consent_is_bound_to_packet_and_effective_connection(build, scripted, monkeypatch, base):
    from freehand import model_request
    conn=model_request.Connection('session', {'provider':'openai-chat','model':'mock','api_base':base},'fixture',
                                  base.startswith('https:'))
    monkeypatch.setattr(model_request, 'resolve', lambda name: conn)
    calls=[]
    def complete(route, system, user, *, allow_remote, cap):
        assert allow_remote and cap==1024 and route is conn
        assert 'untrusted document text' in system
        payload=json.loads(user)
        assert set(payload)=={'anchor','anchor_quote','blocks'}
        assert {b['block'] for b in payload['blocks']}=={'1:8','1:9'}
        assert 'a@lan.test' not in user and 'b@bao.test' not in user and 'Đồng ý' not in user
        calls.append(payload)
        return dict(text=json.dumps(dict(status='found',block='1:9',quote=ADJACENT)), model='actual-model',
                    usage=dict(input_tokens=123,output_tokens=10))
    monkeypatch.setattr(model_request,'complete',complete)
    monkeypatch.setattr(f,'local',no_local)
    run, make=build
    common=['--question','same-price','--reviewed-screen','--connection','session']
    args=make(with_adjacent())
    p=run(*args,*common)
    assert p['status']=='source_consent_required' and p['connection_calls']==0 and not calls
    ok=['--allow-remote-source',p['consent_sha256']]
    assert run(*args,*common,'--allow-remote-source','0'*64)['connection_calls']==0 and not calls
    r=run(*args,*common,*ok)
    assert r['status']=='proposal_only' and r['connection_calls']==1 and r['local_calls']==0
    assert r['proposal']['raw']=='420.000' and r['initial']['logical']=='undetermined' and 'result' not in r
    assert r['served_model']=='actual-model' and r['usage']['input_tokens']==123
    conn.config['model']='updated'
    stale=run(*args,*common,*ok)
    assert stale['status']=='source_consent_required' and stale['connection_calls']==0 and len(calls)==1
    assert stale['consent_sha256']!=p['consent_sha256']
    conn.config['model']='mock'
    new_args=make(with_adjacent(ADJACENT.replace('tôi','bên em')),name='other')
    changed=run(*new_args,*common,*ok)
    assert changed['status']=='source_consent_required' and changed['connection_calls']==0 and len(calls)==1


def test_failed_connection_does_not_retry_with_local_or_write_a_fact(build, scripted, monkeypatch):
    from freehand import model_request
    conn=model_request.Connection('work', {'provider':'anthropic','model':'mock','api_base':'https://fake.example'},
                                  'fake.example',True)
    monkeypatch.setattr(model_request,'resolve',lambda name:conn)
    monkeypatch.setattr(f,'local',no_local)
    def down(*a,**kw):
        raise model_request.RequestError('The selected connection failed; no fallback was attempted')
    monkeypatch.setattr(model_request,'complete',down)
    run, make=build
    args=[*make(),'--question','same-price','--reviewed-screen','--connection','work']
    p=run(*args)
    r=run(*args,'--allow-remote-source',p['consent_sha256'])
    assert r['status']=='connection_unavailable' and r['initial']['logical']=='undetermined' and 'result' not in r
    assert r['connection_calls']==1 and r['local_calls']==0


def test_connection_permission_cannot_be_reused_on_other_branches(build, scripted):
    run, make=build
    args=[*make(),'--question','same-price','--reviewed-screen']
    run(*args,'--allow-remote-source','0'*64,error='requires --connection')
    run(*args,'--connection','session','--local-port',1122,'--model','one',error='Choose only one')
    assert not scripted
