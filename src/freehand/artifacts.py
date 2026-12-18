"""Local, content-addressed document indexes. Never cache a shell command or a model's answer."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sqlite3
import sys
import unicodedata
from pathlib import Path
from typing import Any

from freehand.runtime import auth

MAX_SOURCE = 64_000_000
MAX_TEXT = 128_000_000
MAX_PAGES = 20_000


def normalized(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


def extract(db: sqlite3.Connection, data: bytes, pdf: bool) -> None:
    total = 0

    def insert(page: int, text: str) -> None:
        nonlocal total
        total += len(text)
        if total > MAX_TEXT:
            raise ValueError('Too much extracted text for one index.')
        db.execute('INSERT INTO pages VALUES (?, ?, ?)', (page, text, normalized(text)))

    if not pdf:
        text = data.decode('utf-8-sig')
        if '\0' in text:
            raise ValueError('Expected PDF or UTF-8 text.')
        insert(1, text)
        return
    # PDFium is only invoked by the CLI process, never in the multithreaded web server.
    import pypdfium2 as pdfium
    try:
        with pdfium.PdfDocument(data) as doc:
            if len(doc) > MAX_PAGES:
                raise ValueError('Too many pages for one index.')
            for n in range(len(doc)):
                page = doc[n]
                try:
                    text = page.get_textpage()
                    try:
                        insert(n + 1, text.get_text_bounded().replace('\r\n', '\n'))
                    finally:
                        text.close()
                finally:
                    page.close()
            for i, item in enumerate(doc.get_toc()):
                if i >= 50_000:
                    raise ValueError('Too many bookmarks for one index.')
                dest = item.get_dest()
                index = dest.get_index() if dest else None
                page_no = index + 1 if index is not None and 0 <= index < len(doc) else None
                db.execute('INSERT INTO toc VALUES (?, ?, ?)', (item.level, item.get_title(), page_no))
    except pdfium.PdfiumError as exc:
        raise ValueError(f'Cannot read PDF: {exc}') from exc


def index(db: sqlite3.Connection, data: bytes, pdf: bool) -> bool:
    # An interrupted writer leaves no committed tables. Concurrent branches wait for just one extraction.
    with db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('PRAGMA user_version').fetchone()[0] == 1:
            return True
        db.execute('CREATE TABLE pages (page INTEGER PRIMARY KEY, text TEXT, folded TEXT)')
        db.execute('CREATE TABLE toc (level INTEGER, title TEXT, page INTEGER)')
        extract(db, data, pdf)
        db.execute('PRAGMA user_version=1')
    return False


@contextlib.contextmanager
def open_index(path: Path):
    """Keep the hash and all page reads on the same document snapshot."""
    if not path.is_file():
        raise ValueError('Choose a regular document file.')
    with path.open('rb') as stream:
        data = stream.read(MAX_SOURCE + 1)
    if len(data) > MAX_SOURCE:
        raise ValueError('The local indexing limit is 64 MB.')
    pdf = b'%PDF-' in data[:1024] or path.suffix.lower() == '.pdf'
    version = 'text-v1'
    if pdf:
        import pypdfium2 as pdfium
        version = f'pdf-v1-{pdfium.PYPDFIUM_INFO}'
    digest = hashlib.sha256(data).hexdigest()
    folder = auth.home() / 'artifacts' / version
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(folder / (digest + '.sqlite'), timeout=120)) as db:
        hit = index(db, data, pdf)
        yield db, digest, hit


def query(path: Path, *, page: int | None = None, search: str | None = None, toc: bool = False,
          offset: int = 0, limit: int = 20) -> dict[str, Any]:
    if not 1 <= limit <= 100 or not 0 <= offset <= MAX_TEXT:
        raise ValueError('Use a limit from 1 to 100 and a nonnegative offset.')
    if search is not None and not normalized(search):
        raise ValueError('Give a nonempty search phrase.')
    with open_index(path) as (db, digest, hit):
        count, blank = db.execute("SELECT count(*), sum(folded = '') FROM pages").fetchone()
        result: dict[str, Any] = dict(sha256=digest, cache='hit' if hit else 'built', pages=count,
                                      blank_pages=blank, bookmarks=db.execute('SELECT count(*) FROM toc').fetchone()[0])
        if page is not None:
            if not 1 <= page <= count:
                raise ValueError(f'Page must be between 1 and {count}.')
            row = db.execute('SELECT substr(text, ?, 12001) FROM pages WHERE page=?', (offset + 1, page))
            chunk = row.fetchone()[0]
            result.update(page=page, text=chunk[:12000])
            if len(chunk) > 12000:
                result['next_offset'] = offset + 12000
        elif search is not None or toc:
            if toc:
                rows = db.execute('SELECT level, substr(title,1,350), page FROM toc ORDER BY rowid LIMIT ? OFFSET ?',
                                  (limit + 1, offset))
                keys = ('level', 'title', 'page')
            else:
                # The stored search form folds case and whitespace, so use it for offsets and preserve the
                # original text separately for exact citations via --page.
                rows = db.execute('SELECT page, substr(folded, max(1,instr(folded, :phrase)-110),350) FROM pages '
                                  'WHERE instr(folded, :phrase) > 0 ORDER BY page LIMIT :limit OFFSET :offset',
                                  {'phrase': normalized(search or ''), 'limit': limit + 1, 'offset': offset})
                keys = ('page', 'preview')
            matches = [dict(zip(keys, row)) for row in rows]
            result['results'] = matches[:limit]
            if len(matches) > limit:
                result['next_offset'] = offset + limit
        return result


def register(sub: Any) -> None:
    p = sub.add_parser('artifact', help='index a PDF or UTF-8 document locally and retrieve pages or bookmarks')
    p.add_argument('file', type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--page', type=int, help='one-based physical page, up to 12000 characters')
    mode.add_argument('--search', help='literal case-insensitive phrase, one result per matching page')
    mode.add_argument('--toc', action='store_true', help='list embedded PDF bookmarks')
    p.add_argument('--limit', type=int, default=20, help='maximum results, 1 to 100')
    p.add_argument('--offset', type=int, default=0, help='skip this many results (characters with --page)')
    p.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    try:
        result = query(args.file, page=args.page, search=args.search, toc=args.toc,
                       limit=args.limit, offset=args.offset)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f'artifact: {exc}', file=sys.stderr)
        return 1
    # A branch may inherit the log directory. Only count accesses made in this session.
    if directory := os.environ.get('FREEHAND_SESSION'):
        root = Path(directory)
        with contextlib.suppress(OSError):
            with (root / 'log' / f'artifacts-{root.name}.bin').open('ab') as log:
                log.write(b'H' if result['cache'] == 'hit' else b'B')
    print(json.dumps(result, ensure_ascii=False))
    return 0
