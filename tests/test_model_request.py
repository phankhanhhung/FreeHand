"""The standalone request uses provider transport but never an agent transcript or tools."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading

import pytest

from freehand import cli, model_request as m, session
from freehand.runtime import providers


@contextmanager
def fake_http(then):
    recorded = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            recorded.append((self.path, dict(self.headers), body))
            code, body, extra = then(self.path, body)
            self.send_response(code)
            self.send_header('Content-Type', 'text/event-stream' if isinstance(body, bytes) else 'application/json')
            for k,v in extra.items():
                self.send_header(k,v)
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=http.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{http.server_port}/v1', recorded
    finally:
        http.shutdown()
        worker.join()
        http.server_close()


def result(path, body):
    if path.endswith('/responses'):
        reply = {'status':'completed','output':[{'type':'message','role':'assistant',
                 'content':[{'type':'output_text','text':'one answer'}]}], 'model':'served',
                 'usage':{'input_tokens':17,'output_tokens':3}}
    else:
        reply = {'choices':[{'message':{'role':'assistant','content':'one answer'},'finish_reason':'stop'}],
                 'model':'served','usage':{'prompt_tokens':17,'completion_tokens':3}}
    return 200,reply,{}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv('FREEHAND_HOME',str(tmp_path/'home'))
    monkeypatch.delenv('FREEHAND_SESSION',raising=False)
    monkeypatch.setenv('NF_TEST_KEY','fixture-only-key')
    return tmp_path


def saved(base, backend='openai-chat'):
    cfg = {'provider':backend,'auth':'api_key','model':'saved-test','api_base':base,'api_key_env':'NF_TEST_KEY',
           'request_extra':{'messages': ['never forward me'],'tools': ['not a tool'],'model':'not-selected'}}
    session.write_settings({'active_connection':'default','connections':{'work':{'name':'My connection','config':cfg},
                            'default':{'name':'Default','config':{'provider':'openai-responses','model':'default'}}}})
    return cfg


@pytest.mark.parametrize('backend', ['openai-chat','openai-responses'])
def test_named_connection_real_wire_is_isolated_and_does_not_activate_profile(settings, monkeypatch, backend):
    monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:9')
    monkeypatch.setenv('NO_PROXY','')
    with fake_http(result) as (base, wire):
        saved(base,backend)
        before = session.settings_path().read_bytes()
        conn = m.resolve('My connection')
        assert not conn.remote
        out = m.complete(conn,'system only','exact user')
        assert out['text']=='one answer' and out['model']=='served' and out['usage']['input_tokens']==17
        assert session.settings_path().read_bytes()==before
    (path,headers,request),=wire
    assert request['model']=='saved-test' and request['tools']==[]
    assert headers['Authorization']=='Bearer fixture-only-key'
    text=json.dumps(request)
    assert 'system only' in text and 'exact user' in text
    assert 'never forward me' not in text and 'default' not in text and 'fixture-only-key' not in text
    if backend=='openai-responses':
        assert path=='/v1/responses' and not request['store'] and 'previous_response_id' not in request
        assert len(request['input'])==1
    else:
        assert path=='/v1/chat/completions' and [r['role'] for r in request['messages']]==['system','user']


def test_session_selection_does_not_read_chat_or_default(settings, monkeypatch, capsys):
    with fake_http(result) as (base, wire):
        cfg=saved(base)|{'model':'session-test'}
        current=settings/'session'
        current.mkdir()
        (current/'config.json').write_text(json.dumps(cfg))
        # A transcript directory in place of a file would break any attempt to open it as history.
        (current/'transcript.json').mkdir()
        monkeypatch.setenv('FREEHAND_SESSION',str(current))
        monkeypatch.setattr('sys.stdin',io.TextIOWrapper(io.BytesIO(b'{"system":"instruction","user":"question"}')))
        assert cli.main(['complete','--connection','session'])==0
        assert json.loads(capsys.readouterr().out)['connection']['model']=='session-test'
    assert len(wire)==1 and wire[0][2]['model']=='session-test'
    assert {p.name for p in current.iterdir()}=={'config.json','transcript.json'}


def test_redirect_and_external_consent_do_not_send_another_request(settings, monkeypatch):
    with fake_http(lambda p,b:(307,{'secret':'never print me'},{'Location':'/v1/redirected'})) as (base,wire):
        saved(base)
        with pytest.raises(m.RequestError,match='HTTP 307') as e:
            m.complete(m.resolve('work'),'system instruction','user source')
        assert 'never print me' not in str(e.value) and len(wire)==1
    saved('https://api.example.test/v1')
    monkeypatch.setattr(m.Agent,'credentials',lambda *a:pytest.fail('Resolve consent before credentials'))
    with pytest.raises(m.RequestError,match='approve sending'):
        m.complete(m.resolve('work'),'system instruction','private')


@pytest.mark.parametrize('cfg,detail', [
    ({'auth':'chatgpt','provider':'openai-responses','api_base':'https://example.test/v1'},'official Responses'),
    ({'auth':'google','provider':'anthropic','api_base':'https://example.test/v1'},'Vertex'),
    ({'api_base':'http://example.test/v1'},'HTTPS'),
    ({'api_base':'https://u:secret@example.test/v1'},'without user info'),
    ({'provider':'copilot'},'support Chat'),
])
def test_no_fallback_for_misconfigured_connection(settings,monkeypatch,cfg,detail):
    current=settings/'session'
    current.mkdir()
    (current/'config.json').write_text(json.dumps({'model':'session-test',**cfg}))
    monkeypatch.setenv('FREEHAND_SESSION',str(current))
    with pytest.raises(m.RequestError,match=detail):
        m.resolve('session')


def test_model_error_does_not_return_tool_calls_or_echo_credentials(settings,monkeypatch):
    saved('http://127.0.0.1:1/v1')
    def rejected(self, agent, token, mode):
        assert token=='fixture-only-key'
        return {'status':'completed','output':{'role':'assistant','content':token}}
    monkeypatch.setattr(providers.Chat,'send',rejected)
    with pytest.raises(m.RequestError,match='unexpected output') as e:
        m.complete(m.resolve('work'),'system','user')
    assert 'fixture-only-key' not in str(e.value)


def test_anthropic_messages_wire_has_no_tools_or_proxy(settings, monkeypatch):
    monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:9')
    monkeypatch.setenv('NO_PROXY','')

    def messages(path, body):
        events = [
            {'type':'message_start','message':{'id':'msg_fake','type':'message','role':'assistant',
                 'content':[], 'model':'anthropic-mock', 'stop_reason':None,'stop_sequence':None,
                 'usage':{'input_tokens':5,'output_tokens':0}}},
            {'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}},
            {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'A bounded answer.'}},
            {'type':'content_block_stop','index':0},
            {'type':'message_delta','delta':{'stop_reason':'end_turn','stop_sequence':None},'usage':{'output_tokens':4}},
            {'type':'message_stop'},
        ]
        return 200, (''.join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)).encode(), {}

    with fake_http(messages) as (base, wire):
        saved(base.removesuffix('/v1'),'anthropic')
        out=m.complete(m.resolve('work'),'one system','one user')
        assert out['text']=='A bounded answer.' and out['model']=='anthropic-mock'
    (path,headers,request),=wire
    assert path.split('?')[0]=='/v1/messages' and request['tools']==[] and request['system']=='one system'
    assert [r['role'] for r in request['messages']]==['user']
    assert {k.lower():v for k,v in headers.items()}['x-api-key']=='fixture-only-key'


def test_chatgpt_shape_and_selected_sign_in_without_real_auth(settings,monkeypatch):
    from freehand.runtime import auth
    class Store:
        def access_token(self, force=False):
            return 'fixture-only-sign-in'
    monkeypatch.setattr(auth,'Store',Store)
    calls=[]
    def post(agent,url,headers,body,read):
        calls.append((url,headers,body))
        return result('/responses',body)[1]
    monkeypatch.setattr(providers,'_post',post)
    cfg=saved(providers.Responses.api_base,'openai-responses')
    del cfg['api_key_env']
    cfg['auth']='chatgpt'
    current=settings/'session'
    current.mkdir()
    (current/'config.json').write_text(json.dumps(cfg))
    monkeypatch.setenv('FREEHAND_SESSION',str(current))
    assert m.complete(m.resolve('session'),'system','user',allow_remote=True)['text']=='one answer'
    (url,headers,body),=calls
    assert url==providers.Responses.api_base+'/responses' and headers['Authorization']=='Bearer fixture-only-sign-in'
    assert body.get('stream') and body['store'] is False and 'max_output_tokens' not in body


def test_one_shot_disallows_legacy_stream_retry_or_tool_call(settings,monkeypatch):
    with fake_http(lambda p,b:(400,{'error':'stream_options not supported'},{})) as (base,wire):
        saved(base)
        with pytest.raises(m.RequestError,match='HTTP 400'):
            m.complete(m.resolve('work'),'system','user')
        assert len(wire)==1
    saved('http://127.0.0.1:1/v1')
    out={'status':'completed','output':{'role':'assistant','content':'text','tool_calls':[
        {'id':'unused-id','type':'function','function':{'name':'should_not_run','arguments':'{}'}}]}}
    monkeypatch.setattr(providers.Chat,'send',lambda *a:out)
    with pytest.raises(m.RequestError,match='text only'):
        m.complete(m.resolve('work'),'system','user')
