"""An isolated text request through a Freehand connection, not another agent turn."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit
from uuid import uuid4

from freehand import connections, session
from freehand.runtime import providers
from freehand.runtime.agent import Agent

MAX_INPUT = 96_000
MAX_TEXT = 24_000


class RequestError(ValueError):
    pass


@dataclass
class Connection:
    name: str
    config: dict
    host: str
    remote: bool

    def public(self):
        return dict(name=self.name, provider=self.config['provider'], model=self.config['model'],
                    host=self.host, remote=self.remote)

    def stamp(self):
        # Include the actual route, including deployment mapping and auth mode, not credentials.
        data = json.dumps([self.name, self.config], sort_keys=True, ensure_ascii=False).encode('utf-8')
        return hashlib.sha256(data).hexdigest()


def resolve(name):
    try:
        if name == 'session':
            root = os.environ.get('FREEHAND_SESSION')
            if not root:
                raise RequestError('No active Freehand session; choose a saved connection by name or ID')
            cfg = json.loads((Path(root)/'config.json').read_text(encoding='utf-8'))
        else:
            profiles = connections.materialize(session.read_settings())['connections']
            ids = [i for i, p in profiles.items() if i == name or p['name'] == name]
            if len(ids) != 1:
                raise RequestError('Expected exactly one saved connection with that name or ID')
            cfg = connections.picker_config(ids[0], Path.cwd())
        if not isinstance(cfg, dict) or not cfg.get('model'):
            raise RequestError('The selected connection has no model')
        name_api = cfg.get('provider') or providers.RESPONSES
        if name_api not in (providers.CHAT, providers.RESPONSES, providers.ANTHROPIC):
            raise RequestError('Isolated text requests support Chat, Responses and Anthropic Messages')
        prov = providers.get(name_api)
        base = cfg.get('api_base') or prov.api_base
        u = urlsplit(base)
        if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment:
            raise RequestError('Use a connection address without user info, query or fragment')
        try:
            loopback = ipaddress.ip_address(u.hostname).is_loopback
        except ValueError:
            loopback = False
        if u.scheme != 'https' and not (u.scheme == 'http' and loopback):
            raise RequestError('Use HTTPS or a literal loopback HTTP address')
        mode = cfg.get('auth') or 'auto'
        if mode == 'chatgpt' and (name_api != providers.RESPONSES or base.rstrip('/') != prov.api_base.rstrip('/')):
            raise RequestError('ChatGPT sign-in requires the official Responses endpoint')
        if mode == 'google' and not (name_api == providers.ANTHROPIC and providers.VERTEX.fullmatch(base)):
            raise RequestError('Google sign-in requires a supported Vertex endpoint')
        checked = {k:cfg[k] for k in ('model','api_key_env','accounts','reasoning_effort') if k in cfg}
        checked.update(provider=name_api, api_base=base, auth=mode)
        host = u.hostname + (f':{u.port}' if u.port else '')
        return Connection(name, checked, host, not loopback)
    except RequestError:
        raise
    except Exception:
        # Settings diagnostics can contain private endpoints or credential names; do not forward raw errors.
        raise RequestError('Cannot read the selected Freehand connection') from None


class _Request:
    isolated_text = True
    user_agent = Agent.user_agent

    def __init__(self, cfg, system, user, cap):
        self.cfg = {**cfg, 'stream': True, 'stream_idle_timeout_ms': 35_000, 'max_output_tokens': cap,
                    'mid_turn_steering': 'off', 'prompt_cache_key': False}
        self.meta = {'session_id': uuid4().hex}
        self.provider = providers.get(cfg['provider'])
        self.prompt = system
        self.items = [self.provider.user([{'type':'input_text', 'text':user}])]
        self.tools = []
        self.request_ends = []
        self._response_started = False

    def sending(self, *args):
        pass

    def _on_stream(self, *args):
        pass

    def _check_cancel(self):
        pass


def complete(conn, system, user, *, allow_remote=False, cap=4096):
    if conn.remote and not allow_remote:
        raise RequestError('This connection is remote; approve sending this text explicitly')
    if any(not isinstance(s, str) or not s.strip() or len(s) > MAX_INPUT or '\0' in s for s in (system, user)):
        raise RequestError('Expected bounded, nonempty system and user text')
    if type(cap) is not int or not 1 <= cap <= 8192:
        raise RequestError('Invalid output token limit')
    request = _Request(conn.config, system, user, cap)
    try:
        secret, mode = Agent.credentials(request)
        out = request.provider.send(request, secret, mode)
        if out.get('status') != 'completed' or out.get('refusal'):
            raise RequestError('The provider did not return a complete answer')
        _, calls, reply = request.provider.digest(out, False)
        if calls or not isinstance(reply, str) or not reply.strip() or len(reply) > MAX_TEXT:
            raise RequestError('The connection did not return bounded text only')
        model = out.get('model') or conn.config['model']
        if not isinstance(model, str) or len(model) > 256 or (secret and (secret in reply or secret in model)):
            raise RequestError('The connection returned unexpected output')
        usage = out.get('usage') or {}
        counts = {k: usage[k] for k in ('input_tokens', 'output_tokens') if type(usage.get(k)) is int and usage[k] >= 0}
        return dict(text=reply, model=model, usage=counts,
                    connection=conn.public())
    except RequestError:
        raise
    except providers.HTTPStatusError as e:
        status = e.status if type(e.status) is int and 100 <= e.status <= 599 else 'unknown'
        raise RequestError(f'The selected connection returned HTTP {status}; no fallback was attempted') from None
    except Exception:
        raise RequestError('The selected connection failed; no fallback was attempted') from None
    finally:
        if hasattr(request.provider, 'close'):
            request.provider.close()


def run(args):
    try:
        if sys.stdin.isatty():
            raise RequestError('Supply a JSON object with system and user on stdin')
        raw = sys.stdin.buffer.read(2 * MAX_INPUT * 4 + 1024)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.keys() != {'system', 'user'}:
            raise RequestError('Expected exactly system and user text on stdin')
        reply = complete(resolve(args.connection), payload['system'], payload['user'], allow_remote=args.allow_remote)
    except RequestError as e:
        print(f'freehand complete: {e}', file=sys.stderr)
        return 1
    except (ValueError, OSError, RecursionError):
        print('freehand complete: invalid request JSON', file=sys.stderr)
        return 1
    print(json.dumps(reply, ensure_ascii=False))
    return 0


def register(sub):
    cmd = sub.add_parser('complete', help='one isolated text request using a selected Freehand connection')
    cmd.add_argument('--connection', required=True, help='session, or the exact saved connection name or ID')
    cmd.add_argument('--allow-remote', action='store_true',
                     help='allow sending stdin text to the selected remote service')
    cmd.set_defaults(func=run)
