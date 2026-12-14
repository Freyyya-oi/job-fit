import sqlite3
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from functools import lru_cache
from urllib.parse import quote

from . import __version__
from .protocol import Fault, canonical, digest, payload_hash, strict_load

SCHEMA_VERSION = 7
IMMUTABLE_V4 = ("resume_versions", "resume_builds", "resume_checks", "resume_inspections", "resume_reviews")
IMMUTABLE_V3 = ('template_inspections', 'template_versions', 'application_versions', 'snapshots', 'snapshot_experiences', 'artifact_versions', 'generations', 'generation_cancellations', 'retrieval_failures')
IMMUTABLE_V2 = ('source_imports', 'source_parses', 'source_blocks', 'draft_versions', 'decisions', 'retrieval_receipts')
IMMUTABLE = ("sources", "authorizations", "mutations", "experience_versions", "profile_versions", "requests", "schema_migrations")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def migration(version=1):
    return (Path(__file__).parent / f"migrations/{version:03}.sql").read_text(encoding="utf-8")


def migrate_v2(db, hook=lambda _: None):
    """Caller owns the transaction; DDL, version and receipt commit together."""
    for statement in migration(2).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    for table in IMMUTABLE_V2:
        for action in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
    db.execute('UPDATE workspace_meta SET schema_version=2')
    db.execute('PRAGMA user_version=2')
    db.execute('INSERT INTO schema_migrations VALUES(2,?,?,?)', (digest(migration(2).encode()), now(), __version__))


def connect(path, readonly=False, create=False, timeout=5):
    mode = "ro" if readonly else ("rwc" if create else "rw")
    # Encode the native extended path as the URI path (not its authority).
    # VFS selection alone does not fix long backup/WAL journal paths on Windows.
    # URI mode=ro/rw/rwc remains enforced instead of falling back to implicit create.
    uri = ('file:' + quote('\\\\?\\' + str(path.absolute()), safe=':')) if os.name == 'nt' else path.as_uri()
    db = sqlite3.connect(uri + '?mode=' + mode, uri=True, timeout=timeout, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA temp_store=MEMORY")
    if readonly:
        db.execute("PRAGMA query_only=ON")
    else:
        db.execute("PRAGMA synchronous=FULL")
    return db


def migrate_v3(db, hook=lambda _: None):
    for statement in migration(3).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    for table in IMMUTABLE_V3:
        for action in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
    db.execute('UPDATE workspace_meta SET schema_version=3')
    db.execute('PRAGMA user_version=3')
    db.execute('INSERT INTO schema_migrations VALUES(3,?,?,?)', (digest(migration(3).encode()), now(), __version__))


def migrate_v4(db, hook=lambda _: None):
    for statement in migration(4).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    for table in IMMUTABLE_V4:
        for action in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
    db.execute('UPDATE workspace_meta SET schema_version=4')
    db.execute('PRAGMA user_version=4')
    db.execute('INSERT INTO schema_migrations VALUES(4,?,?,?)', (digest(migration(4).encode()), now(), __version__))


def migrate_v5(db, hook=lambda _: None):
    for statement in migration(5).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    for table in ("deliveries",):
        for action in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
    db.execute('UPDATE workspace_meta SET schema_version=5')
    db.execute('PRAGMA user_version=5')
    db.execute('INSERT INTO schema_migrations VALUES(5,?,?,?)', (digest(migration(5).encode()), now(), __version__))


def migrate_v6(db, hook=lambda _: None):
    for statement in migration(6).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    for action in ('UPDATE', 'DELETE'):
        db.execute(f"CREATE TRIGGER generations_no_{action.lower()} BEFORE {action} ON generations BEGIN SELECT RAISE(ABORT,'immutable history'); END")
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise Fault('FILE_CORRUPT', 'Generation migration produced invalid references')
    db.execute('UPDATE workspace_meta SET schema_version=6')
    db.execute('PRAGMA user_version=6')
    db.execute('INSERT INTO schema_migrations VALUES(6,?,?,?)', (digest(migration(6).encode()), now(), __version__))


def migrate_v7(db, hook=lambda _: None):
    """Stable read-only SQL views; no data rewrite or new generation state."""
    for statement in migration(7).split(';'):
        if statement.strip():
            db.execute(statement)
            hook('upgrade_transaction')
    db.execute('UPDATE workspace_meta SET schema_version=7')
    db.execute('PRAGMA user_version=7')
    db.execute('INSERT INTO schema_migrations VALUES(7,?,?,?)', (digest(migration(7).encode()), now(), __version__))


@contextmanager
def transaction(db, write=True):
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def initialize(db, workspace_id, hook=None):
    sql = migration()
    with transaction(db):
        for statement in sql.split(";"):
            if statement.strip():
                db.execute(statement)
                if hook:
                    hook("init_schema_transaction")
        for table in IMMUTABLE:
            for action in ("UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable history'); END")
        db.execute("INSERT INTO workspace_meta VALUES(1,?,1,0,?)", (workspace_id, now()))
        db.execute("INSERT INTO schema_migrations VALUES(1,?,?,?)", (digest(sql.encode()), now(), __version__))
        db.execute("PRAGMA user_version=1")


def verify(db):
    try:
        meta = db.execute("SELECT * FROM workspace_meta WHERE singleton=1").fetchone()
        if not meta or meta["schema_version"] not in range(1, SCHEMA_VERSION + 1) or db.execute("PRAGMA user_version").fetchone()[0] != meta['schema_version']:
            raise Fault("SCHEMA_INCOMPATIBLE", "Unknown database schema version; explicit migration required")
        rows = db.execute("SELECT version,checksum FROM schema_migrations ORDER BY version").fetchall()
        if len(rows) != meta['schema_version'] or any(r['version'] != i or r['checksum'] != digest(migration(i).encode()) for i, r in enumerate(rows, 1)):
            raise Fault("SCHEMA_INCOMPATIBLE", "Migration checksum mismatch")
        if schema_signature(db) != expected_signature(meta['schema_version']):
            raise Fault("SCHEMA_INCOMPATIBLE", "Database tables, indexes or immutable triggers differ from shipped schema")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchall():
            raise Fault("FILE_CORRUPT", "Database integrity or foreign keys failed")
        return dict(meta)
    except sqlite3.DatabaseError as exc:
        raise Fault("SCHEMA_INCOMPATIBLE", "Unrecognized or damaged database; not adopted") from exc


def schema_signature(db):
    return tuple(tuple(r) for r in db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"))


@lru_cache(maxsize=7)
def expected_signature(version=1):
    # Pure in-memory reference, never create/repair tables in the user's DB.
    db = sqlite3.connect(":memory:", isolation_level=None)
    try:
        initialize(db, "ws_schema_reference")
        if version >= 2:
            with transaction(db):
                migrate_v2(db)
        if version >= 3:
            with transaction(db):
                migrate_v3(db)
        if version >= 4:
            with transaction(db):
                migrate_v4(db)
        if version >= 5:
            with transaction(db):
                migrate_v5(db)
        if version >= 6:
            with transaction(db):
                migrate_v6(db)
        if version >= 7:
            with transaction(db):
                migrate_v7(db)
        return schema_signature(db)
    finally:
        db.close()


def replay(db, req):
    row = db.execute("SELECT * FROM requests WHERE request_id=?", (req["request_id"],)).fetchone()
    if row:
        if row["payload_hash"] != payload_hash(req) or row["command"] != req["command"]:
            raise Fault("REQUEST_ID_REUSED", "Request ID already belongs to a different payload")
        value = strict_load(row["response_json"].encode())
        if value["ok"]:
            value["replayed"] = True
        return value
    pending = db.execute("SELECT payload_hash FROM file_operations WHERE request_id=?", (req["request_id"],)).fetchall()
    if any(row[0] != payload_hash(req) for row in pending):
        raise Fault("REQUEST_ID_REUSED", "Request ID belongs to an in-flight operation")


def receipt(db, req, response):
    db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?)", (req["request_id"], req["command"], payload_hash(req),
               "success" if response["ok"] else "rejected", canonical(response).decode(), now()))


def cas_head(db, table, id_column, object_id, expected, new_revision):
    """Internal primitive, not a business confirmation or public SQL interface."""
    if (table, id_column) not in (("experience_heads", "experience_id"), ("profile_head", "profile_id")):
        raise ValueError("unsupported head")
    if expected == 0:
        if db.execute(f"SELECT 1 FROM {table} WHERE {id_column}=?", (object_id,)).fetchone():
            raise Fault("VERSION_CONFLICT", "Head already exists")
        db.execute(f"INSERT INTO {table} VALUES(?,?)", (object_id, new_revision))
    elif db.execute(f"UPDATE {table} SET revision=? WHERE {id_column}=? AND revision=?", (new_revision, object_id, expected)).rowcount != 1:
        raise Fault("VERSION_CONFLICT", "Head revision changed")
