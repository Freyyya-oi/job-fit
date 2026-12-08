"""Recoverable immutable backup publication; future business publishers reuse gate/ledger.

No restore switch, mutable work replacement, or source ingestion is exposed here.
"""
import os
from contextlib import closing, nullcontext
from datetime import datetime, timedelta, timezone

from . import __version__
from .protocol import Fault, canonical, digest, fingerprint, payload_hash, strict_load, success, validate
from .store import connect, now, receipt, replay, transaction, verify
from .workspace import new_id
from . import resources


def manifest_hash(manifest):
    return fingerprint({k: manifest[k] for k in ("manifest_version", "main_file", "files", "environment_requirements")})


class Operations:
    def __init__(self, ws):
        self.ws = ws

    def row(self, db, operation_id):
        row = db.execute("SELECT * FROM file_operations WHERE operation_id=?", (operation_id,)).fetchone()
        if not row:
            raise Fault("RESOURCE_NOT_FOUND", "Operation not found")
        return dict(row)

    def descriptor(self, row):
        desc = strict_load(row["manifest_json"].encode())
        oid = row["operation_id"]
        expected_stage = self.ws.relative + "/.staging/operations/" + oid + "/payload"
        expected_final = self.ws.relative + "/backups/" + desc["backup_id"]
        if (desc.get("stage") != expected_stage or desc.get("final") != expected_final or
                row["kind"] != "backup" or row["resource_key"] != "workspace" or
                payload_hash(desc["request"]) != row["payload_hash"]):
            raise Fault("FILE_CORRUPT", "Operation descriptor mismatch")
        self.ws.paths.managed(self.ws.relative, desc["stage"], {".staging"})
        self.ws.paths.managed(self.ws.relative, desc["final"], {"backups"})
        return desc

    def inventory(self, db):
        """Stage-1 supported authority: config and registered source bytes.

        Refuse future/unknown files instead of silently omitting them. Later stages
        must extend this authoritative inventory before enabling their writers.
        """
        expected = {self.ws.relative + "/workspace.json"}
        for r in db.execute("SELECT relative_path,file_hash FROM sources WHERE kind='file'"):
            path = self.ws.paths.managed(self.ws.relative, r[0], {"sources"})
            if not path.is_file():
                raise Fault("FILE_MISSING", "Registered source is missing")
            if digest(path.read_bytes()) != r[1]:
                raise Fault("FILE_CORRUPT", "Registered source hash differs")
            expected.add(r[0])
        if db.execute('PRAGMA user_version').fetchone()[0] >= 3:
            from .templates import members
            for row in db.execute('SELECT payload_json FROM template_versions'):
                expected.update(members(self.ws, strict_load(row[0].encode())['manifest']))
        if db.execute('PRAGMA user_version').fetchone()[0] >= 4:
            from .resumes import current
            for row in db.execute('SELECT payload_json FROM resume_versions'):
                r = strict_load(row[0].encode())
                if not r.get('latest_only'):
                    expected.update(resources.members(self.ws,r['manifest'])[0])
            for row in db.execute('SELECT v.payload_json FROM resume_heads h JOIN resume_versions v USING(resume_id,revision)'):
                r = strict_load(row[0].encode())
                m, _ = current(self.ws, r)
                expected.update(r['work_root'] + '/' + f['path'] for f in m['files'])
            for row in db.execute('SELECT payload_json FROM resume_builds'):
                b = strict_load(row[0].encode())
                if b.get('input_manifest'):
                    for f in b['input_manifest']['files']:
                        if f['role'] in resources.ROLES:
                            expected.add(resources.blob_path(self.ws.relative,f['sha256']))
                folder = b['root'].rsplit('/', 1)[0]
                for p in self.ws.paths.walk(folder):
                    if p.is_file(): expected.add(p.relative_to(self.ws.paths.root).as_posix())
            for row in db.execute('SELECT b.payload_json FROM resume_current c JOIN resume_builds b USING(build_id)'):
                b = strict_load(row[0].encode())
                if b['published_pdf']: expected.add(b['published_pdf']['path'])
        if db.execute("PRAGMA user_version").fetchone()[0]>=5:
            from .deliveries import current_export, live_delivery, read as read_delivery
            for row in db.execute("SELECT delivery_id,payload_json FROM deliveries"):
                delivery = strict_load(row[1].encode())
                if live_delivery(delivery):
                    if not current_export(db, delivery):
                        continue
                    expected.update(f['path'] for f in delivery['files'] if '/deliveries/' in f['path'])
                    continue
                expected.update(f["path"] for f in read_delivery(db,self.ws,row[0])["files"])
        # Retain every verified object, including objects left by an interrupted
        # staging attempt. No implicit garbage collection or history migration.
        pool=self.ws.paths.checked(self.ws.relative+'/resources')
        if pool.exists():
            for p in self.ws.paths.walk(self.ws.relative+'/resources'):
                if p.is_file():
                    rel=p.relative_to(self.ws.paths.root).as_posix()
                    if rel!=resources.blob_path(self.ws.relative,'sha256:'+p.name) or digest(p.read_bytes())!='sha256:'+p.name:
                        raise Fault('FILE_CORRUPT','Invalid resource object')
                    expected.add(rel)
        for folder in ("sources", "templates", "applications"):
            for p in self.ws.paths.walk(self.ws.relative + "/" + folder):
                rel = p.relative_to(self.ws.paths.root).as_posix()
                self.ws.paths.checked(rel)
                if p.is_file() and rel not in expected:
                    raise Fault("RECOVERY_REQUIRED", "Unknown managed file requires review; backup will not omit it")
        files = []
        for relative in sorted(expected):
            p = self.ws.paths.checked(relative)
            raw = p.read_bytes()
            if len(raw) > 1024 ** 3:
                raise Fault("INVALID_INPUT", "File exceeds backup member size limit")
            files.append(dict(path=relative, sha256=digest(raw), bytes=len(raw)))
        return files

    def inspect(self, operation_id, connection=None):
        with (nullcontext(connection) if connection is not None else closing(self.ws.db(readonly=True))) as db:
            row = self.row(db, operation_id)
            desc = self.descriptor(row)
            if row['kind'] == 'resume_build':
                resume_pdf = self.publication(db, desc)
            original = db.execute("SELECT payload_hash FROM requests WHERE request_id=?", (row["request_id"],)).fetchone()
        files, actual, limitations = [], [], []
        info = desc.get("backup")
        if info:
            for entry in info["manifest"]["files"]:
                for location in (desc["stage"], desc["final"]):
                    compact=resources.read_map(self.ws,{**info['manifest'],'project_root':location}) if row['kind'] in ('template','resume_source') else None
                    rel = resources.blob_path(self.ws.relative,compact[entry['path']]) if compact and entry['path'] in compact else location + "/" + entry["path"]
                    p = self.ws.paths.checked(rel)
                    if p.is_file():
                        raw = p.read_bytes()
                        ref = dict(path=rel, sha256=digest(raw), bytes=len(raw))
                        files.append(ref)
                        actual.append(ref)
                        if ref["sha256"] != entry["sha256"] or ref["bytes"] != entry["bytes"]:
                            limitations.append("file_hash_mismatch")
                    else:
                        actual.append(dict(path=rel, missing=True))
        # Include complete descriptor and current manifest/marker bytes in CAS.
        for location in (desc["stage"], desc["final"]):
            for name in ("manifest.json", "complete.json", resources.MARKER):
                rel = location + "/" + name
                p = self.ws.paths.checked(rel)
                actual.append(dict(path=rel, hash=digest(p.read_bytes()) if p.is_file() else None))
        # Mutable publication targets and build outputs are part of recovery CAS.
        roots = []
        roots.append(desc['stage'].rsplit('/', 1)[0] + '/rolled-back')
        if row['kind'] == 'resume_source':
            roots.append(desc['resume']['work_root'])
            roots.append(desc['stage'].rsplit('/', 1)[0] + '/before')
        if row['kind'] == 'resume_build':
            roots += [desc['stage'], desc['final'], self.ws.relative + '/applications/' + desc['application_id'] + '/builds/current']
            path = self.ws.paths.checked(resume_pdf)
            actual.append(dict(path=resume_pdf, hash=digest(path.read_bytes()) if path.is_file() else None))
        for root in roots:
            p = self.ws.paths.checked(root)
            actual.append(dict(path=root, exists=p.exists()))
            if p.is_dir():
                for member in sorted(self.ws.paths.walk(root)):
                    if member.is_file():
                        raw = member.read_bytes()
                        ref = dict(path=member.relative_to(self.ws.paths.root).as_posix(), sha256=digest(raw), bytes=len(raw))
                        actual.append(ref); files.append(ref)
        active = row["state"] not in ("registered", "quarantined")
        if row["state"] == "registered" and not original:
            limitations.append("registered_without_receipt")
        state_hash = fingerprint(dict(row=row, actual=actual, receipt=dict(original) if original else None))
        actions = (["rollback", "quarantine"] if desc.get('rollback_started') else ["resume", "rollback", "quarantine"]) if active else []
        return dict(operation_id=operation_id, original_request_id=row["request_id"], kind=row["kind"],
                    state=row["state"], expected_state_hash=state_hash, recoverable=active,
                    actions=actions, files=files[:1000], limitations=sorted(set(limitations)))

    def journal(self, db, oid):
        row = self.row(db, oid)
        self.ws.write_json(".staging/operations/" + oid + "/journal.json",
                           dict(schema_version=1, workspace_id=self.ws.identity()["workspace_id"], operation=row))

    def set_state(self, db, oid, state, desc, token):
        with transaction(db):
            lease = db.execute("SELECT * FROM resource_leases WHERE resource_key='workspace'").fetchone()
            if not lease or lease["token"] != token or lease["operation_id"] != oid or lease["expires_at"] <= now():
                raise Fault("OPERATION_IN_PROGRESS", "Execution lease expired or fenced", oid)
            db.execute("UPDATE file_operations SET state=?,manifest_json=?,updated_at=? WHERE operation_id=?",
                       (state, canonical(desc).decode(), now(), oid))
        self.journal(db, oid)

    def lease(self, db, oid):
        token = new_id("lease")
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        # Caller holds OS gate: a crashed writer cannot retain file publication rights.
        with transaction(db):
            db.execute("INSERT INTO resource_leases VALUES('workspace',?,?,?) ON CONFLICT(resource_key) DO UPDATE SET operation_id=excluded.operation_id,token=excluded.token,expires_at=excluded.expires_at", (oid, token, expiry))
            db.execute("UPDATE file_operations SET lease_token=?,lease_expires_at=?,updated_at=? WHERE operation_id=?", (token, expiry, now(), oid))
        return token

    def create(self, req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old = replay(db, req)
            if old:
                return old
            prior = db.execute("SELECT * FROM file_operations WHERE request_id=?", (req["request_id"],)).fetchone()
            if prior:
                if prior["payload_hash"] != payload_hash(req):
                    raise Fault("REQUEST_ID_REUSED", "In-flight ID belongs to different payload")
                raise Fault("RECOVERY_REQUIRED", "Inspect operation then recover using a new request ID", prior["operation_id"])
            if not self.ws.status()["ready"]:
                raise Fault("RECOVERY_REQUIRED", "Workspace requires recovery before backup")
            files = self.inventory(db)
            oid, bid = new_id("op"), new_id("backup")
            desc = dict(backup_id=bid, request=req, stage=self.ws.relative + "/.staging/operations/" + oid + "/payload",
                        final=self.ws.relative + "/backups/" + bid, files=files, backup=None)
            with transaction(db):
                db.execute("INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    oid, req["request_id"], payload_hash(req), "backup", "workspace", "staging", canonical(desc).decode(),
                    canonical({"change_sequence": self.ws.identity()["change_sequence"]}).decode(), None, None, None, now(), now(),
                ))
            token = self.lease(db, oid)
            self.journal(db, oid)
            self.ws.hook("backup_staging")
            return self.finish(db, oid, token)

    def finish(self, db, oid, token, recovery_req=None):
        row = self.row(db, oid)
        desc = self.descriptor(row)
        stage = self.ws.paths.checked(desc["stage"])
        final = self.ws.paths.checked(desc["final"])
        if desc["backup"] is None:
            # A staging crash resumes to a fresh attempt directory, preserving fragments.
            attempt_number = 1
            while (stage / f"c{attempt_number}").exists():
                attempt_number += 1
            attempt = f"c{attempt_number}"
            stage = stage / attempt
            stage.mkdir(parents=True, exist_ok=False)
            captured = self.inventory(db)
            dbtarget = stage / "database/jobfit.sqlite"
            dbtarget.parent.mkdir()
            with closing(connect(dbtarget, create=True)) as target:
                db.backup(target)
                verify(target)
            entries = [dict(path=attempt + "/database/jobfit.sqlite", sha256=digest(dbtarget.read_bytes()), bytes=dbtarget.stat().st_size, role="source")]
            unique_members=set()
            for index, source in enumerate(captured):
                raw = self.ws.paths.checked(source["path"]).read_bytes()
                if digest(raw) != source["sha256"]:
                    raise Fault("SOURCE_CHANGED", "Source changed during backup", oid)
                blob_token=source['sha256'][7:]
                member_name=attempt+'/files/'+blob_token[:2]+'/'+blob_token
                if member_name in unique_members: continue
                unique_members.add(member_name)
                dest = stage / "files" / blob_token[:2] / blob_token
                self.ws.paths.checked(dest.relative_to(self.ws.paths.root).as_posix())
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "xb") as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                entries.append(dict(path=member_name, sha256=source["sha256"], bytes=source["bytes"], role="source"))
            if self.inventory(db) != captured:
                raise Fault("SOURCE_CHANGED", "File membership or bytes changed during backup", oid)
            # Member prefixes retain failed captures without making them restore inputs.
            meta = self.ws.identity()
            manifest = dict(manifest_version=1, hash_algorithm="sha256", project_root=desc["final"], main_file=None,
                            files=sorted(entries, key=lambda x: x["path"]), environment_requirements=[])
            manifest["hash"] = manifest_hash(manifest)
            info = dict(backup_id=desc["backup_id"], workspace_id=meta["workspace_id"], schema_version=meta['schema_version'],
                        manifest=manifest, status="complete", omissions=[], created_at=now())
            validate(info, "Backup")
            desc["backup"] = info
            desc["capture"] = dict(tool_version=__version__, member_layout="sha256", files=captured, database_member=attempt + "/database/jobfit.sqlite")
            self.ws.write_json(desc["stage"][len(self.ws.relative)+1:] + "/manifest.json", desc)
            self.ws.write_json(desc["stage"][len(self.ws.relative)+1:] + "/complete.json", {"manifest_hash": fingerprint(desc)})
            self.set_state(db, oid, "prepared", desc, token)
            self.ws.hook("backup_prepared")
        self.verify_package(desc, final if final.exists() else self.ws.paths.checked(desc["stage"]))
        expected = strict_load(row["expected_head_json"].encode())
        if self.ws.identity()["change_sequence"] != expected["change_sequence"] or self.inventory(db) != desc["capture"]["files"]:
            raise Fault("SOURCE_CHANGED", "Workspace changed since backup capture; retain package for review", oid)
        if not final.exists():
            self.ws.paths.checked(desc["stage"]).rename(final)
        self.set_state(db, oid, "published", desc, token)
        self.ws.hook("backup_published")
        response = success(desc["request"], desc["backup"])
        with transaction(db):
            lease = db.execute("SELECT * FROM resource_leases WHERE resource_key='workspace'").fetchone()
            if not lease or lease["token"] != token or lease["expires_at"] <= now():
                raise Fault("OPERATION_IN_PROGRESS", "Lease lost before registration", oid)
            old = replay(db, desc["request"])
            if old:
                response = old
            else:
                receipt(db, desc["request"], response)
            db.execute("UPDATE file_operations SET state='registered',updated_at=? WHERE operation_id=?", (now(), oid))
            db.execute("DELETE FROM resource_leases WHERE token=?", (token,))
            if recovery_req:
                receipt(db, recovery_req, success(recovery_req, self.inspect(oid, db)))
        self.ws.hook("backup_after_commit")
        self.journal(db, oid)
        return response

    def verify_package(self, desc, location):
        manifest = desc["backup"]["manifest"]
        validate(desc["backup"], "Backup")
        if manifest["hash"] != manifest_hash(manifest) or manifest["project_root"] != desc["final"]:
            raise Fault("FILE_CORRUPT", "Backup manifest fingerprint mismatch")
        marker = self.ws.paths.checked((location / "complete.json").relative_to(self.ws.paths.root).as_posix())
        saved = self.ws.paths.checked((location / "manifest.json").relative_to(self.ws.paths.root).as_posix())
        if not marker.is_file() or not saved.is_file():
            raise Fault("FILE_MISSING", "Backup completion marker/manifest missing")
        if strict_load(saved.read_bytes()) != desc or strict_load(marker.read_bytes()) != {"manifest_hash": fingerprint(desc)}:
            raise Fault("FILE_CORRUPT", "Backup package descriptor changed")
        seen = set()
        for entry in manifest["files"]:
            key = entry["path"].casefold()
            if key in seen:
                raise Fault("FILE_CORRUPT", "Duplicate manifest member")
            seen.add(key)
            p = self.ws.paths.checked((location / entry["path"]).relative_to(self.ws.paths.root).as_posix())
            if not p.is_file():
                raise Fault("FILE_MISSING", "Backup member missing")
            if p.stat().st_size != entry["bytes"] or digest(p.read_bytes()) != entry["sha256"]:
                raise Fault("FILE_CORRUPT", "Backup member differs from manifest")
        member = desc["capture"]["database_member"]
        if member.casefold() not in seen:
            raise Fault("FILE_CORRUPT", "Backup database not in manifest")
        capture_root = member.removesuffix("/database/jobfit.sqlite")
        members = {e["path"]: e for e in manifest["files"]}
        for index, original in enumerate(desc["capture"]["files"]):
            expected_member = resources.capture_member(desc,index,original)
            entry = members.get(expected_member)
            if not entry or (entry["sha256"], entry["bytes"]) != (original["sha256"], original["bytes"]):
                raise Fault("FILE_CORRUPT", "Backup file mapping is incomplete")
        dbpath = self.ws.paths.checked((location / member).relative_to(self.ws.paths.root).as_posix())
        with closing(connect(dbpath, readonly=True)) as saved_db:
            meta = verify(saved_db)
            if saved_db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise Fault("FILE_CORRUPT", "Backup integrity check failed")
            if meta["workspace_id"] != desc["backup"]["workspace_id"]:
                raise Fault("WORKSPACE_MISMATCH", "Backup database identity differs")
            if meta['schema_version'] != desc['backup']['schema_version']:
                raise Fault('FILE_CORRUPT', 'Backup schema version differs from its manifest')
            mappings = {f["path"]: f for f in desc["capture"]["files"]}
            def verify_source(m):
                root=m['project_root']; marker=root+'/'+resources.MARKER
                pooled=None
                if marker in mappings:
                    original=mappings[marker]
                    index=next(i for i,f in enumerate(desc['capture']['files']) if f['path']==marker)
                    p=self.ws.paths.checked((location/resources.capture_member(desc,index,original)).relative_to(self.ws.paths.root).as_posix())
                    pooled=resources.mapping(m,strict_load(p.read_bytes()))
                for f in m['files']:
                    path=resources.blob_path(self.ws.relative,pooled[f['path']]) if pooled and f['path'] in pooled else root+'/'+f['path']
                    if path not in mappings or (mappings[path]['sha256'],mappings[path]['bytes'])!=(f['sha256'],f['bytes']):
                        raise Fault('FILE_CORRUPT','Backup omits immutable source resource')
            for row in saved_db.execute("SELECT relative_path,file_hash FROM sources WHERE kind='file'"):
                if row[0] not in mappings or mappings[row[0]]["sha256"] != row[1]:
                    raise Fault("FILE_CORRUPT", "Backup omits a database file reference")
            if meta['schema_version'] >= 3:
                for row in saved_db.execute('SELECT payload_json FROM template_versions'):
                    m = strict_load(row[0].encode())['manifest']
                    verify_source(m)
            if meta['schema_version'] >= 4:
                for row in saved_db.execute('SELECT payload_json FROM resume_versions'):
                    resume = strict_load(row[0].encode())
                    if not resume.get('latest_only'):
                        verify_source(resume['manifest'])
                for row in saved_db.execute('SELECT payload_json FROM resume_builds'):
                    b=strict_load(row[0].encode())
                    for f in b.get('input_manifest',{}).get('files',[]):
                        if f['role'] in resources.ROLES:
                            path=resources.blob_path(self.ws.relative,f['sha256'])
                            if path not in mappings or (mappings[path]['sha256'],mappings[path]['bytes'])!=(f['sha256'],f['bytes']):
                                raise Fault('FILE_CORRUPT','Backup omits build resource')
            if meta['schema_version'] >= 5:
                for row in saved_db.execute('SELECT payload_json FROM deliveries'):
                    delivery = strict_load(row[0].encode())
                    from .deliveries import current_export, live_delivery
                    if live_delivery(delivery) and not current_export(saved_db, delivery):
                        continue
                    for f in delivery['files']:
                        if live_delivery(delivery) and '/deliveries/' not in f['path']:
                            continue
                        if f['path'] not in mappings or mappings[f['path']]['sha256']!=f['sha256'] or mappings[f['path']]['bytes']!=f['bytes']:
                            raise Fault('FILE_CORRUPT','Backup omits immutable delivery member')
        return desc["backup"]

    def backup_inspect(self, backup_id):
        relative = self.ws.relative + "/backups/" + backup_id
        folder = self.ws.paths.managed(self.ws.relative, relative, {"backups"})
        p = self.ws.paths.checked(relative + "/manifest.json")
        if not p.is_file():
            raise Fault("RESOURCE_NOT_FOUND", "Completed backup not found")
        desc = strict_load(p.read_bytes())
        if desc.get("final") != relative or desc.get("backup_id") != backup_id:
            raise Fault("FILE_CORRUPT", "Backup identity/path mismatch")
        if desc["backup"]["workspace_id"] != self.ws.identity()["workspace_id"]:
            raise Fault("WORKSPACE_MISMATCH", "Backup belongs to another workspace")
        info = dict(self.verify_package(desc, folder))
        info["status"] = "verified"
        return info

    def recover(self, req):
        oid = req["data"]["operation_id"]
        with self.ws.gate(), closing(self.ws.db()) as db:
            old = replay(db, req)
            if old:
                return old
            observed = self.inspect(oid)
            if observed["expected_state_hash"] != req["data"]["expected_state_hash"]:
                raise Fault("VERSION_CONFLICT", "Operation or its files changed; inspect again", oid)
            action = req["data"]["action"]
            if action not in observed["actions"]:
                raise Fault("INVALID_INPUT", "Operation is not recoverable with requested action", oid)
            if req["request_id"] == observed["original_request_id"]:
                raise Fault("REQUEST_ID_REUSED", "Recovery must use a new request ID", oid)
            if action == "resume":
                token = self.lease(db, oid)
                self.finish(db, oid, token, req)
            else:
                if action == 'rollback':
                    desc = self.descriptor(self.row(db, oid))
                    desc['rollback_started'] = True
                    with transaction(db):
                        db.execute('UPDATE file_operations SET manifest_json=? WHERE operation_id=?', (canonical(desc).decode(), oid))
                    self.rollback(db, oid, desc)
                # Both actions close the operation. Rollback has restored mutable
                # targets; quarantine retains the observed bytes in place.
                with transaction(db):
                    db.execute("UPDATE file_operations SET state='quarantined',error_json=?,updated_at=? WHERE operation_id=?",
                               (canonical({"action": action, "retained_in_place": action == 'quarantine', "rolled_back": action == 'rollback'}).decode(), now(), oid))
                    db.execute("DELETE FROM resource_leases WHERE operation_id=?", (oid,))
                    receipt(db, req, success(req, self.inspect(oid, db)))
                self.journal(db, oid)
            response = replay(db, req)
            response["replayed"] = False
            return response

    def rollback(self, db, oid, desc):
        # Retain cancelled, unregistered output under the operation directory,
        # so authoritative inventory cannot mistake it for an unknown live file.
        final = self.ws.paths.checked(desc['final'])
        retained = self.ws.paths.checked(desc['stage'].rsplit('/', 1)[0] + '/rolled-back')
        if final.exists():
            if retained.exists():
                raise Fault('SOURCE_CHANGED', 'Rollback retention path already exists', oid)
            retained.parent.mkdir(parents=True, exist_ok=True)
            final.rename(retained)
