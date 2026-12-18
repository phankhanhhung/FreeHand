"""The account connections use their own login, credential storage and model route."""
from __future__ import annotations

import json
import stat
import threading
import time
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import test_workbench as wb
from fakes import fake_jwt, make_session, meta, say, send_json, send_sse, signed_in_store
from freehand import connections, session
from freehand.runtime import auth, providers
from freehand.runtime.agent import Agent
from freehand.workbench import WorkbenchError

client = wb.client


def codex_token(n=1):
    return fake_jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "account-test"}, "generation": n})


@pytest.fixture()
def fake_codex(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            body = (json.loads(raw) if self.headers.get("Content-Type") == "application/json"
                    else {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()})
            calls.append((self.path, body, {k.lower(): v for k, v in self.headers.items()}))
            if self.path.endswith("/usercode"):
                send_json(self, 200, {"device_auth_id": "pending-login", "user_code": "TEST-CODE", "interval": "1"})
            elif self.path.endswith("deviceauth/token"):
                polls = sum(path.endswith("deviceauth/token") for path, _, _ in calls)
                if polls == 1:
                    send_json(self, 403, {"error": "deviceauth_authorization_pending"})
                elif polls == 2:
                    send_json(self, 429, {"error": "slow_down"})
                else:
                    send_json(self, 200, {"authorization_code": "test-grant", "code_verifier": "test-verifier"})
            elif self.path == "/oauth/token":
                n = 2 if body["grant_type"] == "refresh_token" else 1
                send_json(self, 200, {"access_token": codex_token(n), "refresh_token": f"test-refresh-{n}",
                                      "expires_in": 3600})
            elif self.path.endswith("/responses") and self.headers["Authorization"] == f"Bearer {codex_token(1)}":
                send_json(self, 401, {"error": "expired"})
            elif self.path.endswith("/responses"):
                send_sse(self, [{"type": "response.output_item.done", "item": say("ok")},
                                {"type": "response.done", "response": {"status": "completed", "output": []}}])
            else:
                send_json(self, 404, {})

    calls = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        base = f"http://127.0.0.1:{httpd.server_port}"
        monkeypatch.setattr(auth, "CODEX_AUTH_BASE", base)
        monkeypatch.setattr(providers, "CODEX_BASE", base + "/backend-api/codex")
        monkeypatch.setitem(providers.ACCOUNT_ROUTES, "codex", (providers.RESPONSES, providers.CODEX_BASE))
        monkeypatch.setitem(session.SERVICES["codex"], "api_base", providers.CODEX_BASE)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield base, calls
        finally:
            httpd.shutdown()
            thread.join()


def test_codex_device_login_cli_and_request(fake_codex, tmp_path, monkeypatch, capsys):
    base, calls = fake_codex
    waits = []
    with monkeypatch.context() as m:
        m.setattr(auth.time, "sleep", waits.append)
        signed_in_store(auth.home())
        store = auth.Store()
        store.set_api_key("ANTHROPIC_API_KEY", "test-key")
        auth.login_codex(store, lambda url, code: None)
    assert waits == [1, 1, 6]
    assert calls[0][:2] == ("/api/accounts/deviceauth/usercode", {"client_id": auth.CODEX_CLIENT_ID})
    assert calls[1][:2] == ("/api/accounts/deviceauth/token", {"device_auth_id": "pending-login",
                                                            "user_code": "TEST-CODE"})
    assert calls[4][:2] == ("/oauth/token", {"client_id": auth.CODEX_CLIENT_ID, "grant_type": "authorization_code",
                                           "code": "test-grant", "code_verifier": "test-verifier",
                                           "redirect_uri": f"{base}/deviceauth/callback"})
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    cfg = session.SERVICES["codex"]
    h = make_session(tmp_path, cfg["api_base"], auth=cfg["auth"], stream=False, max_output_tokens=1000)
    assert Agent(h).run() == 0
    assert meta(h)["finish_summary"] == "ok" and meta(h)["auth"] == "codex"
    requests = [row for row in calls if row[0].endswith("/responses")]
    assert [row[0] for row in requests] == ["/backend-api/codex/responses"] * 2
    for n, (_, body, headers) in enumerate(requests, 1):
        assert headers["authorization"] == f"Bearer {codex_token(n)}"
        assert headers["chatgpt-account-id"] == "account-test" and headers["originator"] == "freehand"
        assert "session-id" in headers and body["stream"] and not body["store"]
        assert "max_output_tokens" not in body
    assert calls[-2][:2] == ("/oauth/token", {"client_id": auth.CODEX_CLIENT_ID, "grant_type": "refresh_token",
                                            "refresh_token": "test-refresh-1"})
    assert store.codex_token() == codex_token(2)
    store.set_codex(None)
    assert not store.has_codex() and store.has_login() and store.api_keys()["ANTHROPIC_API_KEY"] == "test-key"


def test_codex_deadline_and_terminal_refresh(tmp_path, monkeypatch):
    store = auth.Store(tmp_path)
    clock = [0.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(auth.time, "sleep", lambda n: clock.__setitem__(0, clock[0] + n))
    monkeypatch.setattr(auth, "_device_post", lambda *_: {"user_code": "CODE", "device_auth_id": "id", "interval": 5})
    with pytest.raises(auth.AuthError, match="Timed out"):
        auth.login_codex(store, lambda *_: None, timeout=1)
    assert not store.has_codex()
    store.set_codex({"access_token": codex_token(), "refresh_token": "retired", "expires_at": 0})

    def reject(url, *_args, **_kwargs):
        from io import BytesIO
        raise urllib.error.HTTPError(url, 400, "test error", None,
                                     BytesIO(b'{"error":{"code":"invalid_grant","detail":"secret"}}'))

    monkeypatch.setattr(auth, "post_form", reject)
    with pytest.raises(auth.NeedLogin, match=r"Open Settings → Models → OpenAI Codex"):
        store.codex_token()
    assert not store.has_codex()


@pytest.mark.parametrize("service", ["codex"])
@pytest.mark.parametrize("override", [{"api_base": "https://gateway.example/v1"},
                                      {"gateway": {"api_base": "https://gateway.example/v1"}},
                                      {"provider": "openai-chat"}])
def test_account_credentials_never_use_custom_routes(tmp_path, monkeypatch, service, override):
    cfg = {**session.SERVICES[service], **override}
    cfg.pop("label")
    with pytest.raises(WorkbenchError, match="authentication requires"):
        connections.validate(cfg)
    runner = Agent(tmp_path)
    runner.cfg.update(cfg)
    monkeypatch.setattr(auth.Store, "codex_token", lambda *_: pytest.fail("read the Codex credential"))
    with pytest.raises(auth.NeedLogin, match="authentication requires"):
        runner.credentials()


def test_web_codex_sign_in_tracks_only_the_device_code(client, monkeypatch):
    release = threading.Event()

    def login(store, notify):
        notify("https://auth.openai.com/codex/device", "WEB-CODE")
        assert release.wait(5)
        store.set_codex({"access_token": codex_token(), "refresh_token": "test-refresh",
                         "expires_at": time.time() + 900})

    monkeypatch.setattr(auth, "login_codex", login)
    try:
        status, data = client.request("/api/login", {"service": "codex"})
        assert status == 200 and data["signin"]["code"] == "WEB-CODE"
        assert client.request("/api/login", {"service": "chatgpt"})[0] == 409
    finally:
        release.set()
    wb.wait_until(lambda: client.hub.signin.get("done"))
    status, data = client.request("/api/settings")
    assert status == 200 and data["signin"]["code"] is None and data["signin"]["done"]
    assert "test-refresh" not in json.dumps(data) and codex_token() not in json.dumps(data)
    status, data = wb.get(client, "connections")
    preset = next(row for row in data["presets"] if row["id"] == "codex")
    assert status == 200 and not preset["signin"]
    status, data = wb.post(client, "connection", name="Codex", config=preset["config"], default=True)
    assert status == 200, data
    assert client.request("/api/settings")[1]["current"] == "codex"
    assert client.request("/api/logout", {"service": "codex"})[0] == 200 and not auth.Store().has_codex()
