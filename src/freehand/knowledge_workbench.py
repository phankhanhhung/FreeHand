"""Single-registry, single-namespace localhost UI. No browser-selected paths, ingestion or K execution."""
from __future__ import annotations

import argparse
import contextlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import secrets
import sqlite3
import sys
import threading
from time import sleep
from urllib.parse import parse_qsl, urlencode, urlsplit

from freehand import knowledge, knowledge_aliases, knowledge_alignment, knowledge_store
from freehand import knowledge_views as views


def fields(query: str) -> dict:
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=16, errors='strict')
    if len(dict(pairs)) != len(pairs):
        raise ValueError('Tham số bị lặp.')
    return dict(pairs)


class Workbench:
    def __init__(self, path: Path, namespace: str, actor: str | None = None, impact: Path | None = None):
        self.uri = path.resolve(strict=True).as_uri()
        self.name = path.name
        self.namespace = knowledge.text(namespace, 'namespace', r'[\w.-]+')
        self.actor = knowledge.text(actor, 'reviewer') if actor is not None else None
        self.entry = secrets.token_urlsafe(32)
        self.token = secrets.token_urlsafe(32)
        self.impact = None
        # Serialize page extraction (PDFium) and decisions in this dedicated process.
        self.lock = threading.Lock()
        with self.connect() as db:
            self.module = knowledge.registry_module(db)
            if impact is not None:
                with impact.open('rb') as stream:
                    data = stream.read(16_000_001)
                if len(data) > 16_000_000:
                    raise ValueError('Impact report exceeds 16 MB')
                r = json.loads(data)
                ids = [r[k] for k in ('before', 'after')]
                if (any(i['namespace'] != self.namespace or i['module'] != self.module for i in ids)
                        or ids[0]['doc'] != ids[1]['doc'] or not isinstance(r['questions'], list)
                        or not db.execute('SELECT 1 FROM documents WHERE doc=? AND sha256 IN (?,?)',
                                          (ids[0]['doc'], ids[0]['sha256'], ids[1]['sha256'])).fetchone()):
                    raise ValueError('Impact report does not match this namespace, module and registered document')
                self.impact = r

    @contextlib.contextmanager
    def connect(self, write: bool = False):
        if write and not self.actor:
            raise PermissionError('Workbench đang ở chế độ chỉ đọc.')
        with self.lock, contextlib.closing(sqlite3.connect(self.uri + ('?mode=rw' if write else '?mode=ro'),
                                                           uri=True, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            if knowledge_store.schema_version(db) not in (2, knowledge_store.VERSION):
                raise ValueError('Workbench requires a v2 or v3 knowledge registry')
            knowledge_store.bind(db, self.namespace)
            yield db

    def review(self, form: dict) -> None:
        if not self.actor or not hmac.compare_digest(self.token.encode(), form.get('token', '').encode()):
            raise PermissionError('Không có quyền duyệt từ biểu mẫu này.')
        if set(form) != {'token', 'kind', 'id', 'version', 'action', 'reason'}:
            raise ValueError('Biểu mẫu không hợp lệ.')
        kind = form['kind']
        if kind not in ('alias', 'alignment') or form['action'] not in ('accept', 'reject', 'reopen'):
            raise ValueError('Quyết định không hợp lệ.')
        reason = knowledge.text(form['reason'], 'reason')
        if len(reason) > 500:
            raise ValueError('Lý do tối đa 500 ký tự.')
        args = argparse.Namespace(id=views.number(form['id']), version=views.number(form['version']),
                                  actor=self.actor, reason=reason, action=form['action'])
        with self.connect(write=True) as db:
            (knowledge_aliases if kind == 'alias' else knowledge_alignment).review(db, args)


def make_server(app: Workbench, port: int = 0) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = 'FreehandWorkbench'

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *args):
            pass  # Do not persist searches, citations or decisions in an access log.

        def send(self, status: int, body: str, mime: str = 'text/html', location: str | None = None):
            data = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', mime + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'self'; form-action 'self'; "
                             "base-uri 'none'; frame-ancestors 'none'")
            if location:
                self.send_header('Location', location)
            self.end_headers()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(data)

        def handle_request(self, write: bool):
            host = f'127.0.0.1:{self.server.server_port}'
            origin_ok = self.headers.get_all('Origin') == ['http://' + host]
            if self.headers.get_all('Host') != [host] or (write and not origin_ok):
                self.send(403, 'Chỉ phục vụ trang Workbench cục bộ.', 'text/plain')
                return
            try:
                target = urlsplit(self.path)
                if target.netloc or target.scheme or len(self.path) > 8192:
                    raise ValueError('Địa chỉ không hợp lệ.')
                parts = target.path.split('/', 2)
                if len(parts) != 3 or not hmac.compare_digest(parts[1].encode(), app.entry.encode()):
                    return self.send(404, 'Dùng đường dẫn riêng khi khởi động Workbench.', 'text/plain')
                route = '/' + parts[2]
                if write:
                    if route != '/review' or target.query:
                        return self.send(404, 'Không có thao tác này.', 'text/plain')
                    if not app.actor:
                        raise PermissionError('Chỉ đọc. Muốn duyệt cần mở bằng --review-as.')
                    if (self.headers.get_content_type() != 'application/x-www-form-urlencoded'
                            or self.headers.get('Transfer-Encoding')
                            or len(self.headers.get_all('Content-Length', [])) != 1):
                        raise ValueError('Cần biểu mẫu cục bộ.')
                    size = views.number(self.headers.get('Content-Length', ''), maximum=8192)
                    form = fields(self.rfile.read(size).decode('utf-8'))
                    app.review(form)
                    url = 'item?' + urlencode({k: form[k] for k in ('kind', 'id')})
                    self.send(303, '', location=url)
                elif route == '/workbench.css':
                    css = Path(__file__).parent / 'web/knowledge.css'
                    self.send(200, css.read_text(encoding='utf-8'), 'text/css')
                elif route in views.ROUTES:
                    with app.connect() as db:
                        body = views.render(db, app, route, fields(target.query))
                    self.send(200, body)
                else:
                    self.send(404, 'Không có trang này.', 'text/plain')
            except PermissionError as e:
                self.send(403, views.layout(app, 'Không thể duyệt', views.h(e)))
            except (ValueError, OSError, sqlite3.Error, KeyError, TypeError, OverflowError) as e:
                self.send(409 if write else 400, views.layout(app, 'Không thể thực hiện', views.h(e)))

        def do_GET(self):
            self.handle_request(False)

        def do_POST(self):
            self.handle_request(True)

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def launcher(name: str, namespace: str, address: str) -> str:
    # The chat preview is sandboxed, and the review UI must not be embedded in any frame.
    target = views.h(address)
    return ('<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
            '<title>Knowledge Workbench</title><h1>Knowledge Workbench</h1>'
            f'<p>{views.h(name)} · {views.h(namespace)}</p>'
            '<p>Trong khung xem trước Freehand: sao chép toàn bộ địa chỉ bên dưới và dán vào thanh địa chỉ '
            'của một tab trình duyệt mới. Không chia sẻ địa chỉ riêng này.</p>'
            f'<textarea readonly rows="3" cols="46" aria-label="Địa chỉ Workbench">{target}</textarea>'
            f'<p><a rel="noopener noreferrer" target="_blank" href="{target}">Mở Workbench ở tab mới</a></p>'
            '<p>Nếu chưa kết nối được, thử lại sau vài giây. Kiểm tra tiến trình Workbench và dùng tệp mở '
            'của lần khởi động mới nhất.</p></html>')


def run(args: argparse.Namespace) -> int:
    try:
        app = Workbench(args.db, args.namespace, args.review_as, args.impact_report)
        if not 0 <= args.port <= 65535:
            raise ValueError('Invalid local port')
        with make_server(app, args.port) as httpd:
            # WSL2 forwards a newly bound loopback port asynchronously. Give the Windows listener a
            # head start before publishing either launcher, without invoking any Windows executable.
            if 'wsl2' in platform.release().lower():
                sleep(1.5)
            address = f'http://127.0.0.1:{httpd.server_port}/{app.entry}/'
            if args.launch_file:
                # A local launcher keeps the private URL out of service logs and chat transcripts.
                with os.fdopen(os.open(args.launch_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w',
                               encoding='utf-8') as f:
                    f.write(launcher(app.name, app.namespace, address))
                print(f'Open local launcher: {args.launch_file}', flush=True)
            else:
                print(address, flush=True)
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as e:
        print(f'knowledge workbench: {e}', file=sys.stderr)
        return 1
    return 0


def register(actions) -> None:
    cmd = actions.add_parser('workbench', help='open a local registry review site (read-only by default)')
    cmd.add_argument('--port', type=int, default=0)
    cmd.add_argument('--launch-file', type=Path, help='write a new private HTML launcher instead of printing the URL')
    cmd.add_argument('--review-as', metavar='ACTOR', help='enable individual, audited review decisions as this actor')
    cmd.add_argument('--impact-report', type=Path, help='show one previously generated impact JSON, never run K')
    cmd.set_defaults(func=run)
