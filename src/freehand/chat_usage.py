"""Per-chat counters, including calls made by another client."""
from __future__ import annotations

import json
import threading
from pathlib import Path


class ChatUsage:
    def __init__(self, directory: Path):
        self.log = directory / 'log'
        self.documents = self.log / f'artifacts-{directory.name}.bin'
        self.lock = threading.Lock()
        self.offset = 0
        self.reset()

    def reset(self):
        self.total = dict(input_tokens=0, output_tokens=0, cached_tokens=0)
        self.last = None
        self.calls = 0
        self.missing = 0

    def update(self):
        # Read only appended, complete records: the journal can contain very large tool outputs.
        with (self.log / 'journal.jsonl').open('rb') as stream:
            if stream.seek(0, 2) < self.offset:
                self.offset = 0
                self.reset()
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                if b'model_call' not in line and b'branch_start' not in line:
                    continue
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        continue
                    if event.get('kind') == 'branch_start':
                        self.reset()
                    if event.get('kind') != 'model_call':
                        continue
                    last = {key: int(event.get(key) or 0) for key in self.total}
                except (ValueError, TypeError, OverflowError):
                    continue
                self.calls += 1
                self.last = last if last['input_tokens'] or last['output_tokens'] else None
                self.missing += self.last is None
                for key in self.total:
                    self.total[key] += last[key]

    def snapshot(self):
        with self.lock:
            try:
                self.update()
            except OSError:
                pass
            try:
                records = self.documents.read_bytes()
            except OSError:
                records = b''
            return dict(total=self.total.copy(), last=self.last, calls=self.calls, missing=self.missing,
                        hits=records.count(b'H'), builds=records.count(b'B'))
