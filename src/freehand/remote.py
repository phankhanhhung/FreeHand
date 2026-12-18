"""Single-owner HTTPS gateway for Freehand. Run behind a trusted local TLS proxy in a dedicated VM."""
from __future__ import annotations

import argparse
from collections import deque
import getpass
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from urllib.parse import urlsplit

from freehand import mobile, server
from freehand.runtime import auth

COOKIE = "__Host-fh"
TTL = 12 * 3600
LOGIN = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width, initial-scale=1"><title>Freehand · Sign in</title>
<style>
body{margin:0;display:grid;min-height:100svh;place-items:center;background:#f6f5ef;color:#173732;
font:16px system-ui}main{width:min(340px,80vw)}h1{font-size:2.2rem;letter-spacing:-.04em;margin:8px 0 32px}
input,button{font:inherit;border:1px solid #b2c1b8;padding:13px;border-radius:9px;width:100%;box-sizing:border-box;
margin:6px 0 20px}button{background:#126354;color:white;cursor:pointer}small{letter-spacing:.12em}
p{color:#983c23}</style><main><small>FREEHAND / PERSONAL</small><h1>Sign in</h1>
<form method=post action=/remote/login><label>Username<input name=user autocomplete=username required></label>
<label>Password<input name=password type=password autocomplete=current-password required></label>
<button>Sign in</button></form><p role=alert>MESSAGE</p></main></html>"""
POLICY = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
          "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**16, r=8, p=2, maxmem=128 << 20).hex()


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(data, f)
    os.replace(f.name, path)


def setup(path, user, password):
    if not user.strip() or len(password) < 14 or len(password.encode()) > 512:
        raise ValueError("Choose a username and a password of at least 14 characters (maximum 512 bytes).")
    salt = secrets.token_hex(16)
    save(path, dict(user=user, salt=salt, verifier=derive(password, salt), keys={}))


def device(path, name, revoke=False):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name):
        raise ValueError("Use a short device name with letters, digits, dash or underscore.")
    data = json.loads(path.read_text())
    key = None
    if revoke:
        del data["keys"][name]
    else:
        key = "fh-" + secrets.token_urlsafe(32)
        data["keys"][name] = digest(key)
    save(path, data)
    return key


class Access:
    def __init__(self, path, origin):
        self.path = path
        self.origin = origin
        self.host = urlsplit(origin).netloc
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]+)?", origin):
            raise ValueError("Expected https://hostname with optional port and no trailing slash")
        self.sessions = {}
        self.attempts = deque()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.read()

    def read(self):
        return json.loads(self.path.read_text())

    def login(self, user, password):
        with self.lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] < now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 6:
                raise server.ApiError(429, "Try again in one minute.")
            self.attempts.append(now)
            data = self.read()
            result = derive(password, data["salt"])
            if not (hmac.compare_digest(data["user"].encode(), user.encode())
                    and hmac.compare_digest(result, data["verifier"])):
                raise server.ApiError(401, "Invalid username or password.")
            self.attempts.clear()
            self.sessions = {k: v for k, v in self.sessions.items() if v[0] > now}
            if len(self.sessions) >= 16:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            self.sessions[digest(token)] = (now + TTL, data["salt"])
            return token

    def valid(self, token):
        with self.lock:
            until, salt = self.sessions.get(digest(token), (0, ""))
            return until > time.monotonic() and salt == self.read()["salt"]

    def mobile_key(self, header):
        if not header.startswith("Bearer fh-"):
            return False
        key = digest(header[7:])
        return any(hmac.compare_digest(key, saved) for saved in self.read()["keys"].values())


class Remote(server.Handler):
    timeout = 35
    access: Access

    def send_header(self, keyword, value):
        # Chromium omits Origin on form submissions under no-referrer. Keep it for same-origin POSTs.
        if keyword.lower() == "referrer-policy":
            value = "same-origin"
        super().send_header(keyword, value)

    def own_host(self):
        return self.headers.get_all("Host") == [self.access.host]

    def stream_active(self):
        return self.access.valid(self.token())

    def token(self):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return cookies[COOKIE].value if COOKIE in cookies else ""

    def allowed(self, changing, query=None, path=""):
        return (self.own_host() and self.access.valid(self.token())
                and (not changing or (self.headers.get("Origin") == self.access.origin
                                      and self.headers.get_content_type() == "application/json")))

    def form(self, message="", status=200):
        self.reply(status, LOGIN.replace("MESSAGE", message).encode(), "text/html; charset=utf-8", POLICY)

    def devices(self, post):
        from html import escape
        from urllib.parse import parse_qs
        result = ""
        if post:
            n = self.headers.get("Content-Length", "")
            if (self.headers.get_content_type() != "application/x-www-form-urlencoded"
                    or not re.fullmatch("[0-9]{1,3}", n)):
                return self.json({"error": "Invalid form"}, 400)
            try:
                fields = parse_qs(self.rfile.read(int(n)).decode(), max_num_fields=2)
                name = fields["name"][0]
                revoke = "revoke" in fields
                with self.access.lock:
                    if not revoke and name in self.access.read()["keys"]:
                        raise ValueError
                    key = device(self.access.path, name, revoke)
                if key:
                    result = ('<p>Save this key now. It is only shown once.</p>'
                              f'<textarea readonly rows="3" style="width:100%">{escape(key)}</textarea>')
            except (ValueError, KeyError):
                return self.form_devices("Choose a new name using letters, digits, underscores or dashes.")
        self.form_devices(result)

    def form_devices(self, result):
        from html import escape
        rows = "".join(f'<form method="post"><input type="hidden" name="name" value="{escape(name)}">'
                       f'<button name="revoke" value="1">Revoke {escape(name)}</button></form>'
                       for name in self.access.read()["keys"])
        html = LOGIN.split("<h1>")[0].replace("Sign in", "Devices")
        html += f"""<h1>Mobile apps</h1><a href="/">Return to Freehand</a>
        <p>Only use trusted apps. Each key can run shell commands as the Freehand user.</p>
        <label>Base URL<input readonly value="{escape(self.access.origin)}/v1"></label>
        <label>Model<input readonly value="freehand"></label>{result}
        <form method=post><label>Device name<input required name=name placeholder="phone"
        pattern="[a-zA-Z0-9_\\-]{{1,48}}"></label><button>Create key</button></form>{rows}
        <form method=post action="/remote/logout"><button>Sign out</button></form></main></html>"""
        self.reply(200, html.encode(), "text/html; charset=utf-8", POLICY)

    def dispatch(self):
        self.close_connection = True
        path = urlsplit(self.path).path
        post = self.command == "POST"
        if not self.own_host() or self.headers.get("Origin", self.access.origin) != self.access.origin:
            return self.json({"error": "Invalid host or origin"}, 403)
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            return self.json({"error": "Expected a single Content-Length"}, 400)
        if path.startswith("/v1/"):
            if not self.access.mobile_key(self.headers.get("Authorization", "")):
                return mobile.error(self, 401, "Invalid device key")
            return mobile.handle(self, path, post)
        if self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            return self.json({"error": "Cross-site request denied"}, 403)
        if post and self.headers.get("Origin") != self.access.origin:
            return self.json({"error": "Expected same-origin request"}, 403)
        if path == "/remote/login" and post:
            from urllib.parse import parse_qs
            n = self.headers.get("Content-Length", "")
            if (self.headers.get_content_type() != "application/x-www-form-urlencoded"
                    or not re.fullmatch("[0-9]{1,4}", n) or int(n) > 4096):
                return self.form("Invalid form.", 400)
            try:
                fields = parse_qs(self.rfile.read(int(n)).decode(), max_num_fields=4)
                token = self.access.login(fields["user"][0], fields["password"][0])
            except (ValueError, KeyError):
                return self.form("Invalid form.", 400)
            except server.ApiError as exc:
                return self.form(str(exc), exc.status)
            return self.redirect(token, TTL)
        if not self.access.valid(self.token()):
            if path == "/" and not post:
                return self.form()
            return self.json({"error": "Sign in again"}, 401)
        if path == "/remote/logout" and post:
            with self.access.lock:
                self.access.sessions.pop(digest(self.token()), None)
            return self.redirect("", 0)
        if path == "/remote":
            return self.devices(post)
        if path == "/" and not post:
            page, kind = server.STATIC["/"]
            page = server.themed(page).replace(b"<html ", b'<html data-remote="1" ', 1)
            page = page.replace(b'<button id="settings"', b'<a href="/remote" class="quiet">Devices</a>'
                                b'<button id="settings"')
            return self.reply(200, page, kind, {"Content-Security-Policy": "default-src 'self'; "
                              "img-src 'self' data: blob:; frame-src 'self' blob:; frame-ancestors 'none'; "
                              "base-uri 'none'; form-action 'self'"})
        return super().do_POST() if post else super().do_GET()

    def redirect(self, token, age):
        cookie = f"{COOKIE}={token}; Max-Age={age}; Path=/; Secure; HttpOnly; SameSite=Strict"
        self.reply(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie,
                                          "Clear-Site-Data": '"cache", "storage"'})

    def do_GET(self):
        try:
            self.dispatch()
        except server.ApiError as exc:
            self.json(exc.payload, exc.status)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    do_POST = do_GET


def make_remote(cwd, path, origin, port=8787):
    access = Access(path, origin)
    httpd, hub = server.make_server(cwd, port)
    httpd.RequestHandlerClass = type("PersonalHandler", (Remote,), {"hub": hub, "access": access})
    return httpd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["setup", "key", "revoke", "serve"])
    parser.add_argument("value", help="Username, device name or HTTPS origin")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    path = auth.home() / "remote.json"
    if args.command == "setup":
        password = getpass.getpass("New password (resets all sessions and device keys): ")
        if password != getpass.getpass("Repeat password: "):
            parser.error("Passwords differ")
        setup(path, args.value, password)
    elif args.command == "serve":
        with make_remote(Path.cwd(), path, args.value, args.port) as httpd:
            httpd.serve_forever()
    else:
        key = device(path, args.value, args.command == "revoke")
        if key:
            print(key)


if __name__ == "__main__":
    main()
