"""Versioned local registry. Each connection exposes one namespace to the existing read queries."""
from __future__ import annotations

import contextlib
import getpass
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from freehand import knowledge_identity

VERSION = 3
SCHEMA = '''
CREATE TABLE namespaces(namespace TEXT PRIMARY KEY, module TEXT NOT NULL);
CREATE TABLE terms(
    namespace TEXT NOT NULL REFERENCES namespaces, kind TEXT NOT NULL, id TEXT NOT NULL,
    label TEXT NOT NULL, k_type TEXT NOT NULL, property TEXT,
    PRIMARY KEY(namespace,kind,id), UNIQUE(namespace,k_type,property)
);
CREATE TABLE names(
    namespace TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, spelling TEXT NOT NULL, folded TEXT NOT NULL,
    PRIMARY KEY(namespace,kind,id,folded), FOREIGN KEY(namespace,kind,id) REFERENCES terms(namespace,kind,id)
);
CREATE INDEX by_name ON names(namespace,kind,folded);
CREATE TABLE relations(
    namespace TEXT NOT NULL REFERENCES namespaces, source TEXT NOT NULL, relation TEXT NOT NULL, target TEXT NOT NULL,
    PRIMARY KEY(namespace,source,relation,target)
);
CREATE TABLE documents(
    namespace TEXT NOT NULL REFERENCES namespaces, doc TEXT NOT NULL, revision INTEGER NOT NULL, path TEXT NOT NULL,
    sha256 TEXT NOT NULL, signature TEXT NOT NULL, PRIMARY KEY(namespace,doc,revision)
);
CREATE INDEX by_digest ON documents(namespace,sha256);
CREATE TABLE links(
    namespace TEXT NOT NULL, doc TEXT NOT NULL, revision INTEGER NOT NULL, page INTEGER NOT NULL,
    entity TEXT, concept TEXT NOT NULL, symbol TEXT, value TEXT, declaration TEXT, quote TEXT NOT NULL,
    FOREIGN KEY(namespace,doc,revision) REFERENCES documents(namespace,doc,revision)
);
CREATE INDEX by_doc ON links(namespace,doc,revision,page);
CREATE INDEX by_entity ON links(namespace,entity,concept);
CREATE INDEX by_concept ON links(namespace,concept);
CREATE INDEX by_declaration ON links(namespace,declaration);
CREATE TABLE proposals(
    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL, entity TEXT NOT NULL, alias TEXT NOT NULL, folded TEXT NOT NULL,
    doc TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(namespace,entity,folded,doc,revision),
    FOREIGN KEY(namespace,doc,revision) REFERENCES documents(namespace,doc,revision),
    CHECK(status IN ('pending','accepted','rejected'))
);
CREATE INDEX proposal_status ON proposals(namespace,status,doc,revision);
CREATE TABLE mentions(
    proposal INTEGER NOT NULL REFERENCES proposals, page INTEGER NOT NULL, start INTEGER NOT NULL,
    rule TEXT NOT NULL, excerpt TEXT NOT NULL, block_hash TEXT NOT NULL,
    PRIMARY KEY(proposal,page,start,rule)
);
CREATE TABLE events(
    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL REFERENCES namespaces, actor TEXT NOT NULL,
    operation TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX events_scope ON events(namespace,id);
'''

# Only these columns are copied from the unversioned v1 format. Never run DDL from the input database.
LEGACY = {
    'registry': 'module', 'terms': 'kind,id,label,k_type,property', 'names': 'kind,id,spelling,folded',
    'relations': 'source,relation,target', 'documents': 'doc,revision,path,sha256,signature',
    'links': 'doc,revision,page,entity,concept,symbol,value,declaration,quote',
}


def event(db: sqlite3.Connection, operation: str, details: dict, actor: str | None = None) -> None:
    db.execute('INSERT INTO main.events(namespace,actor,operation,details) VALUES(scope(),?,?,?)',
               (actor or getpass.getuser(), operation, json.dumps(details, ensure_ascii=False)))


def schema_version(db: sqlite3.Connection) -> int:
    sql = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    tables = {r[0] for r in db.execute(sql)}
    if not tables:
        return 0
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == VERSION and not {'entity_evidence', 'alias_profiles'} <= tables:
        raise ValueError('Incomplete identity schema')
    if version in (2, VERSION) and 'namespaces' in tables and 'events' in tables:
        return version
    if version == 0 and tables == set(LEGACY):
        for name, fields in LEGACY.items():
            if [r[1] for r in db.execute(f'PRAGMA table_info({name})')] != fields.split(','):
                raise ValueError('Invalid legacy registry columns')
        if db.execute('SELECT count(*) FROM registry').fetchone()[0] == 1:
            return 1
    raise ValueError('Not a supported knowledge registry')


def initialize(db: sqlite3.Connection, *, upgrade=False) -> None:
    # executescript would implicitly commit the enclosing transaction.
    schema = ('' if upgrade else SCHEMA) + knowledge_identity.SCHEMA
    for stmt in schema.split(';'):
        if stmt.strip():
            db.execute(stmt)
    db.execute(f'PRAGMA user_version={VERSION}')


def bind(db: sqlite3.Connection, namespace: str) -> None:
    """Use connection-local views to isolate reads. All persistent writes target main.* explicitly."""
    db.create_function('scope', 0, lambda: namespace)
    db.execute('CREATE TEMP VIEW registry AS SELECT module FROM main.namespaces WHERE namespace=scope()')
    for table in ('terms', 'relations', 'documents', 'links'):
        fields = ('rowid AS rowid,' if table == 'links' else '') + LEGACY[table]
        db.execute(f'CREATE TEMP VIEW {table} AS SELECT {fields} FROM main.{table} WHERE namespace=scope()')
    db.execute('CREATE TEMP VIEW current_docs AS SELECT doc,max(revision) AS revision FROM documents GROUP BY doc')
    # Manifest names are global. A role in one document must never seed proposals or bind another document.
    db.execute('''CREATE TEMP VIEW names AS
        SELECT kind,id,spelling,folded FROM main.names WHERE namespace=scope()''')
    knowledge_identity.bind(db)


def copy_registry(db: sqlite3.Connection, target: Path, namespace: str, *, migrate: bool) -> dict:
    """Publish a consistent, checked copy without overwriting the input or any existing output."""
    version = schema_version(db)
    if migrate and version not in (1, 2):
        raise ValueError('migrate expects v1 or v2; use snapshot to back up the current schema')
    if not version:
        raise ValueError('Empty registry')
    if target.exists():
        raise ValueError('Output already exists; choose a new file')
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        tmp = Path(folder) / 'registry.sqlite'
        tmp.touch(mode=0o600)
        with contextlib.closing(sqlite3.connect(tmp)) as dst:
            if migrate and version == 1:
                dst.execute('PRAGMA foreign_keys=ON')
                with dst:
                    dst.execute('BEGIN IMMEDIATE')
                    initialize(dst)
                    dst.create_function('scope', 0, lambda: namespace)
                    module = db.execute('SELECT module FROM registry').fetchone()[0]
                    dst.execute('INSERT INTO namespaces VALUES(?,?)', (namespace, module))
                    for table, fields in LEGACY.items():
                        if table == 'registry':
                            continue
                        slots = ','.join('?' for _ in fields.split(','))
                        rows = db.execute(f'SELECT {fields} FROM {table} ORDER BY rowid')
                        dst.executemany(f'INSERT INTO {table} VALUES(scope(),{slots})', rows)
                    event(dst, 'migrate', {'from_version': 1, 'module': module})
            else:
                db.backup(dst)
                if migrate:
                    with dst:
                        dst.execute('BEGIN IMMEDIATE')
                        initialize(dst, upgrade=True)
                        dst.execute("INSERT INTO events(namespace,actor,operation,details) "
                                    "SELECT namespace,?,'migrate',? FROM namespaces ORDER BY namespace",
                                    (getpass.getuser(), json.dumps({'from_version': 2, 'to_version': VERSION})))
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or dst.execute(
                    'PRAGMA foreign_key_check').fetchone():
                raise ValueError('Registry copy failed integrity check')
        os.link(tmp, target)
    return {'output': str(target), 'schema': VERSION if migrate else version}
