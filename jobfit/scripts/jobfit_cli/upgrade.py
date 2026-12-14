"""Explicit v1 -> v2 upgrade with recoverable configuration publication."""
from contextlib import closing

from .operations import Operations
from .protocol import Fault, payload_hash, strict_load, success
from .store import SCHEMA_VERSION, migrate_v2, migrate_v3, migrate_v4, migrate_v5, migrate_v6, migrate_v7, receipt, replay, transaction, verify


def upgrade(ws, req):
    with ws.gate(), closing(ws.db()) as db:
        meta = verify(db)
        if meta['workspace_id'] != req['workspace_id']:
            raise Fault('WORKSPACE_MISMATCH', 'Upgrade workspace differs')
        journal = ws.path('.staging/upgrade.json')
        if journal.exists():
            saved = strict_load(journal.read_bytes())
            if payload_hash(saved) != payload_hash(req) or saved['request_id'] != req['request_id']:
                raise Fault('RECOVERY_REQUIRED', 'Repeat original workspace upgrade request')
        old = replay(db, req)
        if old:
            if journal.exists():
                cfg = strict_load(ws.path('workspace.json').read_bytes())
                valid = [ws.config(meta['workspace_id'], n) for n in (req['data']['expected_schema_version'], meta['schema_version'])]
                if cfg not in valid:
                    raise Fault('WORKSPACE_MISMATCH', 'Unknown configuration is preserved during upgrade recovery')
                ws.write_json('workspace.json', ws.config(meta['workspace_id'], meta['schema_version']))
                journal.replace(ws.path('.staging/upgrade-completed.json'))
            else:
                ws.identity(req['workspace_id'])
            return old
        d = req['data']
        ws.identity(req['workspace_id'], allow_upgrade=True)
        if d['expected_schema_version'] != meta['schema_version']:
            raise Fault('VERSION_CONFLICT', 'Schema version changed')
        if d['target_schema_version'] not in (meta['schema_version'], meta['schema_version'] + 1) or d['target_schema_version'] > SCHEMA_VERSION:
            raise Fault('SCHEMA_INCOMPATIBLE', 'Unsupported migration target')
        # The package identity is checked directly during recovery because the
        # workspace intentionally reports maintenance while its journal exists.
        ops = Operations(ws)
        relative = ws.relative + '/backups/' + d['backup_id']
        folder = ws.paths.managed(ws.relative, relative, {'backups'})
        descriptor = strict_load(ws.paths.checked(relative + '/manifest.json').read_bytes())
        info = ops.verify_package(descriptor, folder)
        if descriptor['final'] != relative or info['backup_id'] != d['backup_id'] or info['schema_version'] != meta['schema_version']:
            raise Fault('FILE_CORRUPT', 'Upgrade backup identity or schema differs')
        if info['workspace_id'] != meta['workspace_id']:
            raise Fault('WORKSPACE_MISMATCH', 'Upgrade backup belongs to another workspace')
        if not ws.status(allow_upgrade=True)['ready']:
            raise Fault('RECOVERY_REQUIRED', 'Finish pending operations before upgrade')
        ws.write_json('.staging/upgrade.json', req)
        ws.hook('upgrade_journal')
        if meta["schema_version"] == 5 and d["target_schema_version"] == 6:
            db.execute("PRAGMA foreign_keys=OFF")  # Rebuild referenced parent atomically; v6 checks all FKs before commit.
        with transaction(db):
            if meta['schema_version'] == 1 and d['target_schema_version'] == 2:
                migrate_v2(db, ws.hook)
            if meta['schema_version'] == 2 and d['target_schema_version'] == 3:
                migrate_v3(db, ws.hook)
            if meta["schema_version"] == 3 and d["target_schema_version"] == 4:
                migrate_v4(db, ws.hook)
            if meta["schema_version"] == 4 and d["target_schema_version"] == 5:
                migrate_v5(db, ws.hook)
            if meta["schema_version"] == 5 and d["target_schema_version"] == 6:
                migrate_v6(db, ws.hook)
            if meta["schema_version"] == 6 and d["target_schema_version"] == 7:
                migrate_v7(db, ws.hook)
            response = success(req, dict(workspace_id=meta['workspace_id'], schema_version=d['target_schema_version'],
                data_root=ws.relative, ready=True, pending_recovery=0, maintenance=False, blockers=[]))
            receipt(db, req, response)
        ws.hook('upgrade_commit')
        ws.write_json('workspace.json', ws.config(meta['workspace_id'], d['target_schema_version']))
        ws.hook('upgrade_config')
        journal.replace(ws.path('.staging/upgrade-completed.json'))
        return response
