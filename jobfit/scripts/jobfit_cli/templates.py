"""Explicit template inventories; immutable archives, no TeX execution."""
import os
import re
from contextlib import closing

from .ingestion_common import dump, load
from .operations import Operations, manifest_hash
from .protocol import Fault, digest, payload_hash, success, validate
from .store import now, receipt, replay, transaction
from .workspace import new_id
from . import resources


SOURCE_ROLES = {'.tex':'source', '.sty':'style', '.cls':'style', '.otf':'font', '.ttf':'font', '.png':'image', '.jpg':'image', '.jpeg':'image', '.md':'documentation', '.txt':'license'}


def member_role(name):
    return 'license' if 'license' in name.lower() else SOURCE_ROLES.get(os.path.splitext(name)[1].lower())


def members(ws, manifest):
    ws.paths.managed(ws.relative, manifest['project_root'], {'templates'})
    return resources.members(ws, manifest)[0]


def read(db, ws, tid, revision=None):
    if revision is None:
        row = db.execute('SELECT revision FROM template_heads WHERE template_id=?', (tid,)).fetchone()
        if not row:
            raise Fault('RESOURCE_NOT_FOUND', 'Template not found')
        revision = row[0]
    row = db.execute('SELECT payload_json FROM template_versions WHERE template_id=? AND revision=?', (tid, revision)).fetchone()
    if not row:
        raise Fault('VERSION_NOT_FOUND', 'Template version not found')
    result = load(row[0])
    members(ws, result['manifest'])
    return result


def inspect(ws, data):
    root = data['root']
    # Do not accidentally inventory private sources or the whole repository.
    if not (root == 'template' or root.startswith('template/') or root.startswith(ws.relative + '/templates/') or
            (root.startswith('.data/stage-tests/') and '/template' in root)):
        raise Fault('PATH_ROLE_MISMATCH', 'Use template/ or a root-contained template source directory')
    folder = ws.paths.checked(root)
    if not folder.is_dir():
        raise Fault('RESOURCE_NOT_FOUND', 'Template root missing')
    paths = sorted(data.get('source_files', []))
    if len({p.casefold() for p in paths}) != len(paths):
        raise Fault('INVALID_INPUT', 'Duplicate source member')
    candidates, entries, missing = [], [], []
    texts = {}
    for name in paths:
        p = ws.paths.checked(root + '/' + name)
        if not p.is_file():
            missing.append(name)
            continue
        role = member_role(name)
        if role is None:
            raise Fault('INVALID_INPUT', 'Template inventory accepts source/resources/licenses only; no generated PDF or executable')
        raw = p.read_bytes()
        if len(raw) > 20 * 1024 * 1024:
            raise Fault('INVALID_INPUT', 'Template member exceeds 20 MiB')
        entries.append(dict(path=name, sha256=digest(raw), bytes=len(raw), role=role))
        if p.suffix in ('.tex', '.sty', '.cls'):
            try:
                text = re.sub(r'(?<!\\)%[^\n]*', '', raw.decode('utf8'))
            except UnicodeError:
                raise Fault('INVALID_INPUT', 'TeX source must be UTF-8')
            texts[name] = text
            if '\\documentclass' in text:
                candidates.append(name)
    main = data.get('main_file') or (candidates[0] if len(candidates) == 1 else None)
    if main is not None and main not in candidates:
        raise Fault('AMBIGUOUS_MAIN', 'Explicit main must be an inventoried document entry')
    # Literal dependencies are checked; dynamic TeX expansion is deliberately not executed.
    for text in texts.values():
        for dep in re.findall(r'\\(?:input|include)\s*\{([^{}]+)\}', text):
            if '\\' in dep or '#' in dep:
                raise Fault('MISSING_DEPENDENCY', 'Dynamic input requires an explicit supported template adapter')
            name = dep if dep.endswith('.tex') else dep + '.tex'
            if name not in paths:
                missing.append(name)
        for dep in re.findall(r'\\(?:usepackage|RequirePackage)(?:\[[^]]*\])?\{([^{}]+)\}', text):
            for package in dep.split(','):
                name = package.strip() + '.sty'
                if ws.paths.checked(root + '/' + name).is_file() and name not in paths:
                    missing.append(name)
        for font in re.findall(r'([A-Za-z0-9_-]+\.(?:otf|ttf))', text):
            if not any(p.rsplit('/', 1)[-1] == font for p in paths):
                missing.append(font)
    manifest = None
    if entries and main:
        manifest = dict(manifest_version=1, hash_algorithm='sha256', project_root=root, main_file=main,
                        files=entries, environment_requirements=data.get('environment_requirements', []))
        manifest['hash'] = manifest_hash(manifest)
    return dict(inspection_id=new_id('inspection'), root=root, main_candidates=candidates, main_file=main,
        engine='xelatex' if main else None, manifest=manifest, missing=sorted(set(missing)), observed_parameters=[],
        limitations=['explicit_inventory_required' if not paths else 'explicit_inventory_only',
                     'not_compiled; runtime, fonts, dynamic resources and layout require stage 4 validation'])


class Templates(Operations):
    """Reuse operation ledger, leases, CAS inspection and quarantine semantics."""
    def descriptor(self, row):
        d = load(row['manifest_json'])
        if (row['kind'] != 'template' or row['resource_key'] != 'workspace' or
            d['stage'] != self.ws.relative + '/.staging/operations/' + row['operation_id'] + '/payload' or
            d['final'] != self.ws.relative + '/templates/' + d['template_id'] + '/versions/' + str(d['revision']) or
            payload_hash(d['request']) != row['payload_hash']):
            raise Fault('FILE_CORRUPT', 'Template operation descriptor mismatch')
        self.ws.paths.managed(self.ws.relative, d['stage'], {'.staging'})
        self.ws.paths.managed(self.ws.relative, d['final'], {'templates'})
        return d

    def create(self, req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old = replay(db, req)
            if old:
                return old
            prior = db.execute('SELECT operation_id FROM file_operations WHERE request_id=?', (req['request_id'],)).fetchone()
            if prior:
                raise Fault('RECOVERY_REQUIRED', 'Inspect and resume template operation', prior[0])
            if not self.ws.status()['ready']:
                raise Fault('RECOVERY_REQUIRED', 'Resolve pending operations first')
            d = req['data']
            row = db.execute('SELECT payload_json FROM template_inspections WHERE inspection_id=?', (d['inspection_id'],)).fetchone()
            if not row:
                raise Fault('RESOURCE_NOT_FOUND', 'Inspection not found')
            inspection = load(row[0])
            m = inspection['manifest']
            if m is None or not inspection['main_file']:
                raise Fault('AMBIGUOUS_MAIN', 'Provide explicit source inventory and main file')
            if inspection['missing']:
                raise Fault('MISSING_DEPENDENCY', 'Inspection has missing dependencies')
            if m['hash'] != d['expected_manifest_hash']:
                raise Fault('SOURCE_CHANGED', 'Inspection hash differs')
            if d['policy']['main_file'] != m['main_file']:
                raise Fault('REFERENCE_MISMATCH', 'Policy main differs')
            tid = d.get('template_id') or new_id('template')
            head = db.execute('SELECT revision FROM template_heads WHERE template_id=?', (tid,)).fetchone()
            if (head[0] if head else 0) != d['expected_revision']:
                raise Fault('VERSION_CONFLICT', 'Template head changed')
            oid, rev = new_id('op'), d['expected_revision'] + 1
            final = self.ws.relative + '/templates/' + tid + '/versions/' + str(rev)
            desc = dict(request=req, template_id=tid, revision=rev, origin=m['project_root'], storage='resources-v1',
                stage=self.ws.relative + '/.staging/operations/' + oid + '/payload', final=final,
                backup={'manifest':{**m,'project_root':final}})
            with transaction(db):
                db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (oid,req['request_id'],payload_hash(req),'template','workspace','staging',dump(desc),'{}',None,None,None,now(),now()))
            token = self.lease(db, oid)
            self.ws.hook('template_staging')
            return self.finish(db, oid, token)

    def finish(self, db, oid, token, recovery_req=None):
        row = self.row(db, oid)
        d = self.descriptor(row)
        m = d['backup']['manifest']
        stage, final = self.ws.paths.checked(d['stage']), self.ws.paths.checked(d['final'])
        if not final.exists():
            stage.mkdir(parents=True, exist_ok=True)
            files = {}
            for f in m['files']:
                raw = self.ws.paths.checked(d['origin'] + '/' + f['path']).read_bytes()
                if digest(raw) != f['sha256']:
                    raise Fault('SOURCE_CHANGED', 'Template source changed after inspection', oid)
                files[f['path']] = raw
                if d.get('storage') == 'resources-v1' and f['role'] in resources.ROLES:
                    resources.put_blob(self.ws,raw)
                else:
                    resources.atomic(self.ws,d['stage']+'/'+f['path'],raw)
                self.ws.hook('template_member')
            if d.get('storage') == 'resources-v1':
                resources.write_archive(self.ws, {**m, 'project_root': d['stage']}, files)
                resources.members(self.ws, {**m, 'project_root': d['stage']})
            else:
                for name, raw in files.items(): resources.atomic(self.ws, d['stage'] + '/' + name, raw)
                resources.members(self.ws, {**m, 'project_root': d['stage']})
            self.set_state(db, oid, 'prepared', d, token)
            self.ws.hook('template_prepared')
            final.parent.mkdir(parents=True, exist_ok=True)
            stage.rename(final)
        members(self.ws, m)
        self.set_state(db, oid, 'published', d, token)
        self.ws.hook('template_published')
        inp = d['request']['data']
        data = dict(template_id=d['template_id'],revision=d['revision'],manifest=m,policy_revision=d['revision'],is_default=inp['set_default'])
        response = success(d['request'], data)
        with transaction(db):
            head = db.execute('SELECT revision FROM template_heads WHERE template_id=?',(d['template_id'],)).fetchone()
            if (head[0] if head else 0) != inp['expected_revision']:
                raise Fault('VERSION_CONFLICT', 'Template head changed', oid)
            saved = {k:v for k,v in data.items() if k != 'is_default'}
            saved.update(policy=inp['policy'],main_file=m['main_file'])
            db.execute('INSERT INTO template_versions VALUES(?,?,?,?,?)',(d['template_id'],d['revision'],dump(saved),inp['display_name'],now()))
            if inp['set_default']:
                db.execute('UPDATE template_heads SET is_default=0')
            db.execute('INSERT INTO template_heads VALUES(?,?,?) ON CONFLICT(template_id) DO UPDATE SET revision=excluded.revision,is_default=excluded.is_default', (d['template_id'],d['revision'],int(inp['set_default'])))
            db.execute('UPDATE file_operations SET state=?,updated_at=? WHERE operation_id=?',('registered',now(),oid))
            db.execute('DELETE FROM resource_leases WHERE token=?',(token,))
            db.execute('UPDATE workspace_meta SET change_sequence=change_sequence+1')
            receipt(db,d['request'],response)
            if recovery_req:
                receipt(db,recovery_req,success(recovery_req,self.inspect(oid,db)))
            self.ws.hook('template_transaction')
        self.ws.hook('template_commit')
        return response
