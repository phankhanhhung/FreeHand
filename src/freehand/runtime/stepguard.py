"""Explicit dependencies between native Bash calls in ONE response, never across model decisions."""
from __future__ import annotations

import json
import re
from typing import Any

# A shell or an older harness not implementing this protocol must stop before running the body.
PREFIX = "exit 125 # freehand-step"
MAX_STEPS = 16


def label(name: Any) -> bool:
    return isinstance(name, str) and bool(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", name))


def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate step field")
    return row


class Batch:
    """Only successful, actually executed commands can issue receipts. A failed check closes this chain."""

    def __init__(self) -> None:
        self.receipts: dict[str, tuple[int, str | None]] = {}
        self.stopped = False

    def check(self, header: str) -> dict[str, Any]:
        if self.stopped:
            raise ValueError("an earlier step stopped this batch")
        if len(self.receipts) >= MAX_STEPS or len(header) > 4096:
            raise ValueError("step budget exceeded")
        step = json.loads(header[len(PREFIX):], object_pairs_hook=unique)
        if not isinstance(step, dict) or set(step) - {"id", "after", "equals", "output"}:
            raise ValueError("expected id and optional after, equals, output")
        if not label(step.get("id")) or step["id"] in self.receipts:
            raise ValueError("invalid or duplicate step id")
        deps = step.get("after", [])
        if not isinstance(deps, list) or not all(label(d) for d in deps) or len(set(deps)) != len(deps):
            raise ValueError("after must be a list of distinct step ids")
        if any(d not in self.receipts for d in deps):
            raise ValueError("missing successful prerequisite in this response")
        if "equals" in step:
            if len(deps) != 1 or not isinstance(step["equals"], str):
                raise ValueError("equals needs a string and exactly one prerequisite")
            if self.receipts[deps[0]][1] != step["equals"]:
                raise ValueError("prerequisite output did not match exactly")
        if "output" in step and (type(step["output"]) is not int or not 0 <= step["output"] <= 40000):
            raise ValueError("output must be a character limit from 0 to 40000")
        return step
