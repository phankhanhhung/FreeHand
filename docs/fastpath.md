# Fastpath: local reuse and measured execution

An independent integration inspired by [HarnessMM](https://arxiv.org/abs/2610.32813). No additional model,
remote service, or background training. Ordinary Bash calls work as before. Restart `freehand web` to use an updated
runtime and page together. New sessions discover the bundled `fastpath` skill; use `/fastpath` to load it explicitly.

## Documents

```bash
freehand artifact 'report.pdf' --toc --limit 10
freehand artifact 'report.pdf' --search 'project management'
freehand artifact 'report.pdf' --page 145
```

Extraction is on demand, not at upload. The CLI reads a snapshot of at most 64 MB, keyed by SHA-256 of its bytes
and extractor version. Reuse works across sessions and branches of the same OS account. Changing the bytes rebuilds
the index. SQLite transactions prevent a partial extraction from becoming a hit. An index holds **plaintext**,
including the page text, normalized text and bookmarks. It remains after deleting the upload or chat. Remove the
corresponding `~/.freehand/artifacts/<version>/<sha256>.sqlite` when not in use to discard it (`$FREEHAND_HOME`
overrides the root). No model receives the full index; ordinary tool results, including requested passages, can
be sent to the configured model. No OCR or table reconstruction. Search is literal, case/space normalized; pages
start at 1. `--offset` continues from `next_offset` (results, or characters in page mode). Web upload limits
are independent of the local index limit.

For cross-document entity and concept aliases, versioned citations and `kf` forms, see the
[local knowledge registry](knowledge.md).

## Session controls

Open **/context → Session efficiency**. Counts are measured from the local journal, including rewound work. New
branches start their counters at the branch marker. Older sessions without this marker include inherited history.
The branch model picker opens automatically. Escape keeps the inherited model. Subsequent model/effort changes in
the new branch don't set the default for future chats. Project files are still shared.

**Successful command output** limits the text returned to the model in this conversation. It takes effect after
an active turn finishes. File only (0) suppresses even successful reads until changed; use it for status-only work.
Errors use the normal output limit. This is not a privacy control: logs stay on disk and the UI may stream output.

The [skill](../src/freehand/skills/fastpath/SKILL.md) documents explicit step headers. The protocol is only for
several native Bash calls already emitted in the same response. It does not infer dependencies, spawn an agent,
change an argument from tool output, or replay arbitrary operations across turns. Each receipt points to earlier
calls by their one-based index in the same response; the journal records the step and a digest of the command.
A guard failure is not a rollback. Already completed steps stand. Use plain Bash for unrelated commands.

## Offline evaluation

`freehand profile SESSION_ID` returns JSON with measured usage, local tool counters and times. Cost is an estimate
or null when rates are missing. Cache reads/writes are part of total input. Identical commands are not necessarily
redundant. Guarded executions are not counted as proven API savings. No command text is printed by the profiler.

For each skill revision, run the same tasks in independent fresh sessions under matched model/settings. Score each
run using an independent test and include failures. Supply a JSON array, using actual session IDs or unique prefixes:

```json
[{"case":"lookup", "baseline":{"session":"id1","passed":true}, "candidate":{"session":"id2","passed":true}}]
```

`freehand profile --compare pairs.json` exits 0 only if input plus output tokens decrease, at least one candidate
case passed and no formerly passing case failed. Exit 1 rejects the change; exit 2 indicates malformed or missing
evidence. Recheck on held-out cases. This is a comparison aid, not an independent verifier of human-supplied scores.
It never edits a skill, runs a command from a manifest or auto-deploys a candidate.
