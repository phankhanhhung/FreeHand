"""Exercise the remote boundary and mobile adapter over real loopback sockets with scripted model output."""
import http.client
import json
import secrets
import threading
import urllib.parse

import pytest

from fakes import FakeResponses, say
from freehand import remote, session
from freehand.runtime import auth, providers
from test_account_login import codex_token


@pytest.fixture
def gateway(tmp_path, isolated_home):
    path = tmp_path / "access.json"
    origin = "https://chat.example.test"
    password = secrets.token_urlsafe(24)
    remote.setup(path, "owner", password)
    with remote.make_remote(tmp_path, path, origin, 0) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()

        def request(route, body=None, **headers):
            client = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=12)
            fields = {"Host": "chat.example.test", "Origin": origin, "Content-Type": "application/json", **headers}
            if isinstance(body, dict):
                body = json.dumps(body)
            try:
                client.request("POST" if body is not None else "GET", route, body, fields)
                response = client.getresponse()
                return response.status, response.read(), response.headers
            finally:
                client.close()

        try:
            yield request, path, password
        finally:
            httpd.shutdown()
            thread.join()


def test_session(gateway):
    req, path, password = gateway
    assert password not in path.read_text()
    assert req("/api/settings")[0] == 401
    assert req("/", Host="wrong.test")[0] == 403
    assert b"Sign in" in req("/")[1]
    fields = {"Content-Type": "application/x-www-form-urlencoded"}
    form = urllib.parse.urlencode(dict(user="owner", password=password))
    assert req("/remote/login", form, Origin="https://other.test", **fields)[0] == 403
    assert req("/remote/login", form + "oops", **fields)[0] == 401
    status, _, headers = req("/remote/login", form, **fields)
    assert status == 303
    cookie = headers["Set-Cookie"]
    assert all(x in cookie for x in ("Secure", "HttpOnly", "SameSite=Strict"))
    signed = {"Cookie": cookie.split(";")[0]}
    assert b"data-remote" in req("/", **signed)[1]
    assert req("/api/settings", **signed)[0] == 200
    assert req("/v1/models", **signed)[0] == 401
    assert req("/api/login", {}, Origin="null", **signed)[0] == 403
    assert req("/remote", "name=phone", **signed, **fields)[0] == 200
    assert "phone" in json.loads(path.read_text())["keys"]
    assert req("/remote", "name=phone&revoke=1", **signed, **fields)[0] == 200
    assert not json.loads(path.read_text())["keys"]
    assert req("/remote/logout", "", **signed)[0] == 303
    assert req("/api/settings", **signed)[0] == 401


def test_mobile(gateway, monkeypatch):
    req, path, _ = gateway
    key = remote.device(path, "phone")
    assert key not in path.read_text()
    fields = {"Authorization": "Bearer " + key}
    assert req("/api/settings", **fields)[0] == 401
    assert req("/v1/models", **fields)[0] == 200
    route = "/v1/chat/completions"
    assert req(route, {}, **fields)[0] == 400
    fake = FakeResponses([[say("Xin chào")], [say("Hello again")]])
    try:
        monkeypatch.setattr(providers, "CODEX_BASE", fake.url)
        monkeypatch.setitem(providers.ACCOUNT_ROUTES, "codex", (providers.RESPONSES, fake.url))
        monkeypatch.setattr(auth.Store, "codex_token", lambda *args: codex_token())
        monkeypatch.setattr(auth.Store, "has_codex", lambda self: True)
        session.write_settings({"api_base": fake.url, "auth": "api_key"})
        data = {"model": "freehand", "messages": [{"role": "user", "content": "hi"}]}
        assert req(route, data, **fields)[0] == 503
        assert not fake.requests
        session.write_settings({"api_base": fake.url, "auth": "codex"})
        status, body, _ = req(route, data, **fields)
        assert status == 200, body
        assert json.loads(body)["choices"][0]["message"]["content"] == "Xin chào"
        data["messages"].extend([{"role": "assistant", "content": "first reply"}, {"role": "user", "content": "hi"}])
        status, body, _ = req(route, {**data, "stream": True}, **fields)
        assert status == 200 and b"Hello again" in body and body.endswith(b"data: [DONE]\n\n")
        assert "first reply" in json.dumps(fake.requests[-1])
    finally:
        fake.close()
    remote.device(path, "phone", revoke=True)
    assert req("/v1/models", **fields)[0] == 401


def test_rate_limit_and_reset(gateway):
    req, path, password = gateway
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    form = urllib.parse.urlencode(dict(user="owner", password=password))
    _, _, login = req("/remote/login", form, **headers)
    cookie = login["Set-Cookie"].split(";")[0]
    remote.setup(path, "owner", secrets.token_urlsafe(24))
    assert req("/api/settings", Cookie=cookie)[0] == 401
    for _ in range(6):
        assert req("/remote/login", form, **headers)[0] == 401
    assert req("/remote/login", form, **headers)[0] == 429
