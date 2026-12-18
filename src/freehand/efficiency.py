"""A local, on-demand profile of measured work. Repetition is not proof a call was avoidable."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from freehand import export, session


def profile(directory: Path) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    seen: set[bytes] = set()
    cost = model_time = tool_time = 0.0
    known = True
    unmetered = 0
    branch = False
    command = None
    for e in export.journal(directory):
        if not isinstance(e, dict):
            continue
        kind = e.get("kind")
        if kind == "branch_start":
            # Forking copies the parent's journal for history; its work wasn't paid for twice.
            counts.clear()
            seen.clear()
            cost = model_time = tool_time = 0.0
            known, branch, command = True, True, None
            unmetered = 0
        elif kind == "model_call":
            counts["model_calls"] += 1
            if not e.get("input_tokens") and not e.get("output_tokens"):
                unmetered += 1
            for key in ("input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens"):
                counts[key] += int(e.get(key) or 0)
            model_time += float(e.get("latency_s") or 0)
            known = known and e.get("cost_usd") is not None
            cost += float(e.get("cost_usd") or 0)
        elif kind == "tool_call":
            command = None
            if e.get("tool") == "bash":
                try:
                    raw = json.loads(e["args"])
                except (KeyError, TypeError, ValueError):
                    continue
                if isinstance(raw, dict) and isinstance(raw.get("command"), str):
                    command = hashlib.sha256(raw["command"].encode("utf-8", "replace")).digest()
        elif kind == "tool_result" and e.get("tool") == "bash":
            if e.get("skipped"):
                counts["skipped"] += 1
            else:
                counts["commands"] += 1
                counts["guarded"] += int(bool(e.get("requires")))
                counts["failed"] += int(bool(e.get("exit_code") or e.get("killed")))
                tool_time += float(e.get("duration_s") or 0)
                counts["large_outputs"] += int((e.get("chars") or 0) > 10000)
                counts["omitted_chars"] += int(e.get("omitted_chars") or 0)
                if command:
                    counts["repeated"] += int(command in seen)
                    seen.add(command)
            command = None
    keys = ("model_calls", "input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens", "commands",
            "guarded", "failed", "skipped", "large_outputs", "omitted_chars", "repeated")
    result: dict[str, Any] = {key: counts[key] for key in keys}
    result.update(branch=branch, cost_usd=round(cost, 6) if known else None, model_s=round(model_time, 2),
                  unmetered=unmetered,
                  tool_s=round(tool_time, 2),
                  plain_tokens=max(0, counts["input_tokens"] - counts["cached_tokens"] - counts["cache_write_tokens"]))
    return result


def run(args: argparse.Namespace) -> int:
    if args.compare:
        try:
            result = compare(json.loads(args.compare.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            print(f"profile: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2))
        return 0 if result["passes_gate"] else 1
    if args.id:
        directory = session.find(args.id)
    else:
        here = session.for_cwd(Path.cwd(), interactive_only=False)
        directory = Path(here[0]["path"]) if here else None
    if not directory:
        print("No matching session. See `freehand sessions --all`.", file=sys.stderr)
        return 1
    print(json.dumps(profile(directory), indent=2))
    return 0


def compare(rows: Any) -> dict[str, Any]:
    """Offline paired measurements. Scores come from an independent checker, not the agent's final answer."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty array of paired cases.")
    used: set[Path] = set()
    cases: set[str] = set()
    regressions = []
    totals = {arm: Counter() for arm in ("baseline", "candidate")}
    for pair in rows:
        if not isinstance(pair, dict) or not isinstance(pair.get("case"), str) or not pair["case"].strip():
            raise ValueError("Each pair needs a case name.")
        case = pair["case"]
        if case in cases:
            raise ValueError("Duplicate case name.")
        cases.add(case)
        for arm, total in totals.items():
            score = pair.get(arm)
            if not isinstance(score, dict) or type(score.get("passed")) is not bool:
                raise ValueError(f"{arm} needs a session and boolean passed result.")
            sid = score.get("session")
            path = session.find(sid) if isinstance(sid, str) and sid else None
            if not path or path in used:
                raise ValueError("Provide a distinct, unambiguous session for each run.")
            used.add(path)
            measured = profile(path)
            tokens = measured["input_tokens"] + measured["output_tokens"]
            if tokens <= 0 or measured["unmetered"]:
                raise ValueError("Missing token measurements; cannot compare.")
            total.update(passed=int(score["passed"]), tokens=tokens, calls=measured["model_calls"])
        if pair["baseline"]["passed"] and not pair["candidate"]["passed"]:
            regressions.append(case)
    saved = totals["baseline"]["tokens"] - totals["candidate"]["tokens"]
    return {**totals, "cases": len(cases), "regressions": regressions, "token_delta": -saved,
            "passes_gate": not regressions and saved > 0 and totals["candidate"]["passed"] > 0}
