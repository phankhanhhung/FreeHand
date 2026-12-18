"""Text-only Chat Completions for trusted devices. Every request runs a real Freehand agent."""
from __future__ import annotations

import json
import queue
import time
import uuid
from pathlib import Path

from freehand import session
from freehand.runtime import providers
from freehand.control import Controller, ControlError

MODEL = "freehand"
TIMEOUT = 900


def error(handler, status, message):
    handler.json({"error": {"message": message, "type": "freehand_error", "code": status}}, status)


def prompt(data):
    if data.get("model") != MODEL or not isinstance(data.get("stream", False), bool):
        raise ValueError("Use model freehand and a boolean stream flag.")
    if data.get("tools") or data.get("functions") or data.get("n", 1) != 1:
        raise ValueError("Client tools and multiple choices are unsupported.")
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("Expected a nonempty messages array.")
    history = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("system", "developer", "user", "assistant"):
            raise ValueError("Unsupported message role.")
        content = message.get("content")
        if isinstance(content, list) and all(isinstance(p, dict) and p.get("type") == "text"
                                             and isinstance(p.get("text"), str) for p in content):
            content = "\n".join(p["text"] for p in content)
        if not isinstance(content, str):
            raise ValueError("Only text messages are supported.")
        history.append({"role": message["role"], "content": content})
    last = history.pop()
    if last["role"] != "user" or not last["content"].strip():
        raise ValueError("End with a user message.")
    prefix = "Earlier chat (JSON):\n" + json.dumps(history, ensure_ascii=False) + "\n\nUser:\n" if history else ""
    return prefix + last["content"]


def new_agent():
    # Keep stateless callers out of the working directory of the Web UI.
    settings = session.load_settings()
    if settings.get("auth") not in ("codex", "chatgpt") or settings.get("gateway"):
        raise ValueError("Choose a subscription connection as default.")
    mode = settings["auth"]
    # Pin the route even if a web client changes the default concurrently.
    base = providers.CODEX_BASE if mode == "codex" else "https://api.openai.com/v1"
    directory = session.create(None, interactive=True, overrides={
        "provider": providers.RESPONSES, "auth": mode, "api_base": base, "gateway": None,
        "progress_updates": False, "max_turns": 30,
    })
    return Controller(directory, Path(session.info(directory)["cwd"]))


def handle(handler, path, post):
    if path == "/v1/models" and not post:
        return handler.json({"object": "list", "data": [{"object": "model", "id": MODEL,
                                                         "owned_by": "local", "created": 0}]})
    if path != "/v1/chat/completions" or not post:
        return error(handler, 404, "Unsupported route")
    try:
        if int(handler.headers.get("Content-Length", 0)) > 512 * 1024:
            return error(handler, 413, "Request too large.")
        data = handler.body()
        text = prompt(data)
    except ValueError as exc:
        return error(handler, 400, str(exc))
    if not handler.access.slots.acquire(blocking=False):
        return error(handler, 429, "Both mobile workers are busy.")
    try:
        try:
            controller = new_agent()
        except Exception:
            return error(handler, 503, "Check the default connection in Freehand.")
        try:
            respond(handler, controller, text, data.get("stream", False))
        finally:
            if controller.busy:
                controller.interrupt()
            controller.closed = True
            controller.suggestions.cancel()
    finally:
        handler.access.slots.release()


def respond(handler, controller, text, stream):
    base = {"id": "chatcmpl-" + uuid.uuid4().hex, "created": int(time.time()), "model": MODEL}
    inbox = queue.SimpleQueue()

    def listen(event):
        if event["type"] in ("text", "turn_end", "idle"):
            inbox.put(event)

    def write(data):
        handler.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())

    def chunk(delta, finish=None):
        write({**base, "object": "chat.completion.chunk",
               "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})

    with controller.lock:
        controller.listeners.append(listen)
    try:
        controller.send(text)
    except (ControlError, session.SettingsError):
        return error(handler, 503, "Check the default connection in Freehand.")
    if stream:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("Connection", "close")
        handler.end_headers()
        chunk({"role": "assistant"})
    deadline = time.monotonic() + TIMEOUT
    parts = []
    success = False
    while time.monotonic() < deadline:
        try:
            event = inbox.get(timeout=10)
        except queue.Empty:
            if stream:
                handler.wfile.write(b": ping\n\n")
            continue
        if event["type"] == "text":
            parts.append(event["delta"])
            if stream:
                chunk({"content": parts[-1]})
        elif event["type"] == "turn_end":
            success = event["status"] in ("done", "replied")
            if success and not parts and event.get("summary"):
                parts.append(event["summary"])
                if stream:
                    chunk({"content": parts[-1]})
        elif event["type"] == "idle":
            break
    else:
        success = False
    if not success:
        message = "Agent failed or timed out. Check Freehand Web."
        if not stream:
            return error(handler, 502, message)
        write({"error": {"message": message, "type": "agent_error"}})
    elif stream:
        chunk({}, "stop")
    else:
        reply = {"role": "assistant", "content": "".join(parts)}
        return handler.json({**base, "object": "chat.completion",
                             "choices": [{"index": 0, "message": reply, "finish_reason": "stop"}]})
    handler.wfile.write(b"data: [DONE]\n\n")
