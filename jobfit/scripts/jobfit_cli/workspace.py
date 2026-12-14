"""Explicit initialization, read-only diagnosis, bootstrap recovery."""
import json
import os
import sqlite3
import uuid
from contextlib import closing

from .paths import Paths, lock
from .protocol import Fault, canonical, digest, payload_hash, strict_load, success
from .store import connect, initialize, receipt, replay, transaction, verify


def new_id(prefix):
    token = uuid.uuid4().hex
    if prefix in ('app', 'build', 'capture', 'backup'):
        token = token[:20]
    return prefix + "_" + token


class Workspace:
    def __init__(self, root, relative, hook=None):
        self.paths = Paths(root)
        self.relative = relative
        self.directory = self.paths.workspace(relative)
        self.hook = hook or (lambda point: None)

    def path(self, member):
        return self.paths.checked(self.relative + "/" + member)

    def gate(self):
        # Outside the unborn workspace: competing init processes share one lock.
        key = digest(self.relative.encode()).split(":")[1]
        return lock(self.paths, ".data/stage-locks/" + key + ".lock")

    def write_json(self, member, value, pretty=False):
        target = self.path(member)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_member = member + ".tmp-" + uuid.uuid4().hex
        temp = self.path(temp_member)
        with open(temp, "xb") as f:
            f.write(json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8') if pretty else canonical(value))
            f.flush()
            os.fsync(f.fileno())
        self.path(member)
        os.replace(temp, target)

    def config(self, workspace_id, schema_version=1):
        return dict(layout_version=1, workspace_id=workspace_id, schema_version=schema_version,
                    data_root=self.relative, database=self.relative + "/jobfit.sqlite")

    def db(self, readonly=False):
        # Check sidecars as well: SQLite must never follow a pre-existing alias.
        for name in ("jobfit.sqlite", "jobfit.sqlite-wal", "jobfit.sqlite-shm", "jobfit.sqlite-journal"):
            self.path(name)
        return connect(self.path("jobfit.sqlite"), readonly=readonly)

    def identity(self, expected=None, allow_upgrade=False):
        if not allow_upgrade and self.path('.staging/upgrade.json').exists():
            raise Fault('RECOVERY_REQUIRED', 'Upgrade interrupted; repeat original workspace upgrade request')
        if self.path(".staging/bootstrap.json").exists():
            raise Fault("RECOVERY_REQUIRED", "Initialization interrupted; repeat original workspace init request")
        if not self.path("workspace.json").exists() or not self.path("jobfit.sqlite").exists():
            raise Fault("RESOURCE_NOT_FOUND", "Workspace not initialized or configuration/database missing")
        cfg = strict_load(self.path("workspace.json").read_bytes())
        with closing(self.db(readonly=True)) as db:
            meta = verify(db)
        if cfg != self.config(meta["workspace_id"], meta['schema_version']):
            raise Fault("WORKSPACE_MISMATCH", "Workspace configuration differs from selected path/database")
        if expected is not None and expected != meta["workspace_id"]:
            raise Fault("WORKSPACE_MISMATCH", "Request belongs to another workspace")
        return meta

    def status(self, expected=None, allow_upgrade=False):
        if not allow_upgrade and self.path('.staging/upgrade.json').exists():
            with closing(self.db(readonly=True)) as db:
                meta = verify(db)
            if expected is not None and expected != meta['workspace_id']:
                raise Fault('WORKSPACE_MISMATCH', 'Request belongs to another workspace')
            return dict(workspace_id=meta['workspace_id'], schema_version=meta['schema_version'], data_root=self.relative,
                        ready=False, pending_recovery=1, maintenance=True, blockers=['upgrade_recovery_required'])
        bootstrap = self.path(".staging/bootstrap.json")
        if bootstrap.exists():
            journal = strict_load(bootstrap.read_bytes())
            wid = journal.get("workspace_id")
            if expected is not None and expected != wid:
                raise Fault("WORKSPACE_MISMATCH", "Request belongs to another workspace")
            return dict(workspace_id=wid, schema_version=1, data_root=self.relative, ready=False,
                        pending_recovery=1, maintenance=True, blockers=["bootstrap_recovery_required"])
        meta = self.identity(expected, allow_upgrade=allow_upgrade)
        with closing(self.db(readonly=True)) as db:
            pending = db.execute("SELECT count(*) FROM file_operations WHERE state NOT IN ('registered','quarantined')").fetchone()[0]
            broken = []
            for row in db.execute("SELECT relative_path,file_hash FROM sources WHERE kind='file'"):
                p = self.paths.managed(self.relative, row[0], {"sources"})
                if not p.is_file() or digest(p.read_bytes()) != row[1]:
                    broken.append("source_missing_or_corrupt")
            if meta['schema_version'] >= 3:
                from .resources import template_members
                for row in db.execute('SELECT payload_json FROM template_versions'):
                    try:
                        template_members(self, strict_load(row[0].encode())['manifest'])
                    except Fault:
                        broken.append('template_missing_or_corrupt')
        return dict(workspace_id=meta["workspace_id"], schema_version=meta["schema_version"], data_root=self.relative,
                    ready=not pending and not broken, pending_recovery=pending, maintenance=bool(pending),
                    blockers=(["file_operation_recovery_required"] if pending else []) + sorted(set(broken)))

    def init(self, req):
        if req["data"]["data_root"] != self.relative:
            raise Fault("WORKSPACE_MISMATCH", "--workspace and data.data_root differ")
        with self.gate():
            bootstrap = self.path(".staging/bootstrap.json")
            if not bootstrap.exists() and self.path("workspace.json").exists():
                self.identity(req.get("workspace_id"))
                with closing(self.db()) as db, transaction(db):
                    old = replay(db, req)
                    if old:
                        return old
                    response = success(req, self.status(req.get("workspace_id")))
                    receipt(db, req, response)
                return response
            if not bootstrap.exists():
                # Never adopt arbitrary old files, even inside an allowed test path.
                if self.directory.exists():
                    for p in self.paths.walk(self.relative):
                        rel = p.relative_to(self.directory).as_posix()
                        self.path(rel)
                        if p.is_file() and rel != "README.md":
                            raise Fault("WORKSPACE_MISMATCH", "Nonempty uninitialized directory is not adopted")
                if req.get("workspace_id") is not None:
                    raise Fault("WORKSPACE_MISMATCH", "New workspace identity must be generated by tool")
                for folder in ("sources", "templates", "applications", ".staging", "backups"):
                    self.path(folder).mkdir(parents=True, exist_ok=True)
                journal = dict(bootstrap_version=1, workspace_id=new_id("ws"), request=req,
                               payload_hash=payload_hash(req), database_hash=None)
                self.write_json(".staging/bootstrap.json", journal)
                self.hook("init_journal")
            else:
                journal = strict_load(bootstrap.read_bytes())
                if (journal.get("bootstrap_version") != 1 or
                        journal.get("payload_hash") != payload_hash(journal.get("request", {}))):
                    raise Fault("FILE_CORRUPT", "Bootstrap journal is not valid")
                if journal["request"] != req:
                    code = "REQUEST_ID_REUSED" if journal["request"]["request_id"] == req["request_id"] else "RECOVERY_REQUIRED"
                    raise Fault(code, "Resume initialization using its original request")
            staged = self.path(".staging/bootstrap.sqlite")
            final = self.path("jobfit.sqlite")
            if not final.exists():
                if not staged.exists():
                    with closing(connect(staged, create=True)) as db:
                        self.hook("init_database_created")
                        initialize(db, journal["workspace_id"], self.hook)
                else:
                    # SQLite must recover its own hot rollback journal after a
                    # process exit inside the schema transaction. Only this
                    # bootstrap-owned staging database is eligible.
                    for suffix in ("-journal", "-wal", "-shm"):
                        self.path(".staging/bootstrap.sqlite" + suffix)
                    with closing(connect(staged)) as db:
                        empty = not db.execute("SELECT 1 FROM sqlite_master").fetchone()
                        if empty and db.execute("PRAGMA user_version").fetchone()[0] == 0:
                            initialize(db, journal["workspace_id"], self.hook)
                        m = verify(db)
                        if m["workspace_id"] != journal["workspace_id"]:
                            raise Fault("WORKSPACE_MISMATCH", "Staged database identity mismatch")
                journal["database_hash"] = digest(staged.read_bytes())
                self.write_json(".staging/bootstrap.json", journal)
                self.hook("init_prepared")
                self.path("jobfit.sqlite")
                # Windows rename refuses an existing target; gate serializes writers.
                staged.rename(final)
            with closing(connect(final, readonly=True)) as db:
                meta = verify(db)
                if meta["workspace_id"] != journal["workspace_id"]:
                    raise Fault("WORKSPACE_MISMATCH", "Published database identity mismatch")
                committed = replay(db, req)
            if not committed and digest(final.read_bytes()) != journal["database_hash"]:
                raise Fault("FILE_CORRUPT", "Published initialization database changed")
            self.hook("init_before_config")
            cfg = self.config(journal["workspace_id"])
            if self.path("workspace.json").exists():
                if strict_load(self.path("workspace.json").read_bytes()) != cfg:
                    raise Fault("WORKSPACE_MISMATCH", "Unknown configuration will not be overwritten")
            else:
                self.write_json("workspace.json", cfg)
            self.hook("init_after_config")
            response = success(req, dict(workspace_id=journal["workspace_id"], schema_version=1,
                               data_root=self.relative, ready=True, pending_recovery=0, maintenance=False, blockers=[]))
            with closing(self.db()) as db:
                db.execute("PRAGMA journal_mode=WAL")
                with transaction(db):
                    old = replay(db, req)
                    if old:
                        response = old
                    else:
                        receipt(db, req, response)
            self.hook("init_after_commit")
            # Preserve bootstrap evidence, not a destructive cleanup/recreate.
            archive = self.path(".staging/bootstrap-complete.json")
            if archive.exists():
                raise Fault("RECOVERY_REQUIRED", "Unknown completed bootstrap journal exists")
            bootstrap.rename(archive)
            self.hook("response_lost")
            return response


def translate_sql(exc):
    if isinstance(exc, sqlite3.OperationalError) and ("locked" in str(exc).lower() or "busy" in str(exc).lower()):
        return Fault("DB_BUSY", "SQLite busy; query receipt or retry same request")
    return Fault("OUTCOME_UNKNOWN", "Database operation failed; query the original request before retry")
