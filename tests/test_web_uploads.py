"""A real browser uploads documents without a desktop bridge or a client filesystem path."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from fakes import FakeResponses, say
import test_web_e2e_more as e2e

page = e2e.page


@pytest.fixture()
def uploads(tmp_path, isolated_home, page):
    model = FakeResponses([[say("Read the uploaded document.")]])
    httpd, hub = e2e.serve(tmp_path, model.url, page)
    try:
        yield page, model
        assert not page.exceptions
    finally:
        e2e.stop(httpd, model)


def attach_document(page, name="report.docx"):
    page.eval(f"attach([new File([new Uint8Array([80,75,0,255])], {json.dumps(name)}, "
              "{type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'})])")


def test_uploaded_document_preserves_bytes_draft_and_server_path_after_reload(uploads):
    page, model = uploads
    page.eval("setInput('Read this'); grow()")
    attach_document(page, "báo cáo.docx")
    page.wait_for("view.files.length === 1 && !pendingAttachments().length")
    saved = page.eval("view.files[0]")
    assert Path(saved["path"]).read_bytes() == b"PK\x00\xff"
    assert page.eval("input.value") == "Read this"
    page.eval("keepDraft(); saveDrafts(); window.freehandStorage?.flush()")
    page.call("Page.reload")
    page.wait_for("typeof view !== 'undefined' && view.files.length === 1 && Boolean(view.overview)")
    assert page.eval("view.files[0].path") == saved["path"]
    assert "Uploaded file" in page.eval("$('thumbs').textContent")
    page.eval("send()")
    page.wait_for("document.body.textContent.includes('Read the uploaded document.')")
    sent = model.requests[0]["input"][0]["content"][0]["text"]
    assert sent.endswith('Read this\n\n' + json.dumps(saved["path"], ensure_ascii=False))
    assert 'C:\\fakepath' not in sent


def delay_upload(page):
    # Save the real copy first, but hold its HTTP acknowledgement while the user navigates/removes the chip.
    page.eval("window.realApi = api; api = async (url, body) => { "
              "const result = await realApi(url, body); if (url !== '/api/uploads') return result; "
              "return new Promise(resolve => window.finishUpload = () => resolve(result)); }")
    attach_document(page)
    page.wait_for("typeof finishUpload === 'function'")


def test_pending_upload_blocks_send_and_finishes_only_in_its_original_draft(uploads):
    page, model = uploads
    delay_upload(page)
    assert "Uploading" in page.eval("$('thumbs').textContent")
    assert page.eval("$('send').disabled")
    page.eval("send(); send('queue')")
    assert not model.requests and page.eval("view.session") is None
    page.eval("keepDraft(); view.session = 'other'; bringDraft(); finishUpload()")
    page.wait_for("attachmentReads.length === 0")
    assert page.eval("view.files.length") == 0
    page.eval("keepDraft(); view.session = null; bringDraft()")
    assert page.eval("view.files.length === 1 && view.files[0].uploaded")


def test_removing_pending_upload_never_restores_the_card(uploads):
    page, _ = uploads
    delay_upload(page)
    page.eval("$('thumbs').querySelector('button').click(); finishUpload()")
    page.wait_for("attachmentReads.length === 0")
    assert page.eval("view.files.length === 0 && $('thumbs').hidden")


@pytest.mark.parametrize("failure", ["offline", "large"])
def test_upload_failure_keeps_draft_and_blocks_send_until_removed(uploads, failure):
    page, model = uploads
    page.eval("setInput('Keep my question'); grow()")
    if failure == "offline":
        page.eval("window.realApi = api; api = (url, body) => url === '/api/uploads' "
                  "? Promise.reject(Error('Upload offline')) : realApi(url, body)")
        attach_document(page)
    else:
        page.eval("attach([new File([new Uint8Array(UPLOAD_MAX + 1)], 'large.pdf', {type:'application/pdf'})])")
    page.wait_for("Boolean(document.querySelector('#thumbs .bad'))")
    page.eval("send(); send('queue')")
    assert not model.requests and page.eval("view.session") is None
    assert page.eval("input.value") == "Keep my question"
    page.eval("$('thumbs').querySelector('button').click(); send()")
    page.wait_for("document.body.textContent.includes('Read the uploaded document.')")
    assert model.requests[0]["input"][0]["content"][0]["text"].endswith("Keep my question")
