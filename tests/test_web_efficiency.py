"""Session-local output budgets and model choice on a freshly opened branch."""
from __future__ import annotations

import json

import test_web_e2e_more as e2e
from fakes import FakeResponses, call, say
from freehand import session

page = e2e.page


def test_branch_picker_and_local_budget_in_context(tmp_path, page, monkeypatch):
    monkeypatch.setattr('freehand.ui._fetch_models', lambda cfg: ['model-A', 'model-B'])
    session.save_setting('model', 'model-A')
    model = FakeResponses([[say('first')], [call('bash', 1, command='echo check')], [say('second')]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        e2e.send(page, 'Start here')
        page.wait_for(f"{e2e.IDLE} && Boolean(document.querySelector('.foot button[title=\"Branch in new chat\"]'))")
        page.wait_for("document.querySelector('#chat-usage').innerText.includes('90.0%')")
        parent = page.eval('view.session')
        page.eval("document.querySelector('.foot button[title=\"Branch in new chat\"]').click()")
        page.wait_for("Boolean(document.querySelector('.pop.models button[title=\"model-B\"]'))")
        child = page.eval('view.session')
        assert parent != child
        assert page.eval('view.state.usage.calls') == 0
        page.eval("document.querySelector('.pop.models button[title=\"model-B\"]').click()")
        page.wait_for("view.state.model === 'model-B'")
        assert session.read_settings()['model'] == hub.controller(parent).state()['model'] == 'model-A'
        page.eval('showContext()')
        page.wait_for("Boolean(document.querySelector('.efficiency'))")
        assert '0 calls' in page.eval("document.querySelector('.efficiency summary').textContent")
        page.eval("document.querySelector('.efficiency summary').click(); "
                  "const outputCap=document.querySelector('.efficiency select'); outputCap.value='0'; "
                  "outputCap.dispatchEvent(new Event('change'))")
        page.wait_for("!document.querySelector('.efficiency select').disabled")
        assert json.loads((session.sessions_dir() / child / 'config.json').read_text())['success_output_chars'] == 0
        assert 'success_output_chars' not in session.read_settings()
        page.eval('closeDrawer(); input.focus()')
        e2e.send(page, 'Other approach')
        page.wait_for(f"{e2e.IDLE} && document.body.innerText.includes('second')")
        page.wait_for('view.state.usage.calls === 2')
        assert page.eval('view.state.usage.total.input_tokens') == 2003
        assert page.eval('view.state.usage.last.input_tokens') == 1002
        assert page.eval('view.state.usage.total.cached_tokens') == 1800
        assert model.requests[1]['model'] == 'model-B'
        assert 'output saved:' in json.dumps(model.requests[2]['input'])
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)
