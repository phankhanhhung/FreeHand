"""Browser uploads are copies of client bytes, not references to paths on the client machine."""
from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from freehand import server, session
import test_server as api_tests

client = api_tests.client


def payload(name="report.docx", raw=b"PK\x03\x04\x00\xff\x80\r\n"):
    return {"name": name, "data": base64.b64encode(raw).decode("ascii")}


def test_upload_preserves_bytes_and_same_names_do_not_overwrite(client):
    first = client.request("/api/uploads", payload("bảng tính.xlsx"))
    second = client.request("/api/uploads", payload("bảng tính.xlsx", b"second"))
    assert first[0] == second[0] == 200
    a, b = first[1], second[1]
    assert a["name"] == b["name"] == "bảng tính.xlsx"
    assert a["uploaded"] is True and a["size"] == 9
    assert a["path"] != b["path"]
    assert Path(a["path"]).is_relative_to(server.uploads_dir())
    assert Path(a["path"]).read_bytes() == b"PK\x03\x04\x00\xff\x80\r\n"
    assert Path(b["path"]).read_bytes() == b"second"


@pytest.mark.parametrize("name", ["../../escape.docx", r"C:\fakepath\escape.docx", "/tmp/escape.docx"])
def test_client_paths_are_never_used_as_server_destinations(client, name):
    status, saved = client.request("/api/uploads", payload(name))
    assert status == 200
    assert Path(saved["path"]).parent.parent == server.uploads_dir().resolve()
    assert Path(saved["path"]).name == "escape.docx"


@pytest.mark.parametrize("data", [
    {}, {"name": [], "data": ""}, {"name": "file", "data": []},
    {"name": "..", "data": ""}, {"name": "x" * 241, "data": ""},
    {"name": "a.docx", "data": "not base64!"}, {"name": "a.docx", "data": "é"},
])
def test_invalid_uploads_are_rejected_without_creating_files(client, data):
    assert client.request("/api/uploads", data)[0] == 400
    assert not server.uploads_dir().exists()


def test_upload_size_limit_is_enforced_before_and_after_decoding(client, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_MAX", 4)
    assert client.request("/api/uploads", payload(raw=b"1234"))[0] == 200
    assert client.request("/api/uploads", payload(raw=b"12345"))[0] == 413
    assert client.request("/api/uploads", payload(raw=b"1234567"))[0] == 413
    assert len(list(server.uploads_dir().iterdir())) == 1


def test_empty_file_and_windows_reserved_names(client):
    status, saved = client.request("/api/uploads", payload("CON.pdf", b""))
    assert status == 200 and saved["name"] == "_CON.pdf"
    assert Path(saved["path"]).read_bytes() == b"" and saved["size"] == 0


def test_upload_requires_authentication_and_same_origin(client):
    for headers, token in [({}, False), ({"Origin": "https://evil.example"}, True),
                           ({"Host": "evil.example"}, True)]:
        assert client.request("/api/uploads", payload(), headers=headers, token=token)[0] == 403
    assert not server.uploads_dir().exists()


def test_saved_upload_can_be_downloaded_after_server_restart(client):
    _, saved = client.request("/api/uploads", payload())
    client.close()
    restarted = api_tests.Client(client.hub.cwd)
    try:
        session.set_trust(restarted.hub.cwd, True)
        status, made = restarted.request("/api/sessions", {})
        assert status == 200
        query = quote(saved["path"], safe="")
        _, raw = restarted.raw(f"/api/sessions/{made['id']}/download?path={query}")
        assert raw == base64.b64decode(payload()["data"])
    finally:
        restarted.close()


def test_upload_root_does_not_allow_symlinks_outside_it(client, tmp_path):
    controller = SimpleNamespace(cwd=tmp_path / "project", dir=tmp_path / "session",
                                 agent=SimpleNamespace(cfg={}))
    outside = Path(__file__).resolve()
    if any(p == outside or p in outside.parents for p in (Path("/tmp"), Path(server.tempfile.gettempdir()))):
        pytest.skip("The test source is already in an allowed temporary directory")
    server.uploads_dir().mkdir(parents=True, exist_ok=True)
    link = server.uploads_dir() / "escape.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlinks are unavailable")
    with pytest.raises(server.ApiError) as error:
        server.linked_file(controller, str(link))
    assert error.value.status == 404
