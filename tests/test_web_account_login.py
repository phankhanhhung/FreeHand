"""Account connections in the browser never ask for an API key."""
from __future__ import annotations

import threading
import time

import test_web_e2e as e2e
import test_workbench as wb
from freehand.runtime import auth
from test_web_workbench import start

client = wb.client
chrome_page = e2e.chrome_page


def test_codex_device_sign_in_adds_connection(client, chrome_page, monkeypatch):
    finish = threading.Event()

    def login(store, notify):
        notify("https://auth.openai.com/codex/device", "TEST-CODE")
        assert finish.wait(15)
        store.set_codex({"access_token": "test", "refresh_token": "test", "expires_at": time.time() + 900})

    monkeypatch.setattr(auth, "login_codex", login)
    page = chrome_page
    start(page, client, wb.create(client))
    page.eval("window.open = () => null; void openSettings('account', 'codex')")
    sign_in = "[...document.querySelectorAll('.models-simple button')].find(b => b.textContent === 'Sign in to Codex')"
    page.wait_for(f"Boolean({sign_in})")
    assert not page.eval("Boolean(document.querySelector('.models-simple input[type=password]'))")
    page.eval(sign_in + ".click()")
    try:
        progress = "document.querySelector('.models-simple [role=status]')"
        page.wait_for(f"{progress}?.textContent.includes('Enter code TEST-CODE on ChatGPT')")
        assert page.eval(f"{progress}.querySelector('a').href") == "https://auth.openai.com/codex/device"
    finally:
        finish.set()
    page.wait_for("[...document.querySelectorAll('.model-conn')].some(e => e.textContent.includes('OpenAI Codex'))")
    assert client.hub.settings(None)["current"] == "codex" and not page.exceptions
