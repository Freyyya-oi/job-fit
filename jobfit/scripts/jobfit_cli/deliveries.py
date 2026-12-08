"""Immutable, recoverable publication bound to exact reviewed source/PDF bytes."""
import os
from contextlib import closing
from . import resumes, builds, generation as gen
from .artifacts import require
from .ingestion_common import dump, load, source_ref
from .operations import Operations
from .protocol import Fault, digest, payload_hash, success, validate
from .store import transaction, replay, receipt, now
from .workspace import new_id

SUPPORTED={'delivery export','delivery read'}


def dependencies(r):
    """Minimum runtime declaration for the sole reviewed template adapter."""
    result=[dict(name='xelatex',kind='runtime',bundled=False,requirement='Installed XeLaTeX with LaTeX2e article class'),dict(name='Times New Roman' if any(f['role']=='font' for f in r['manifest']['files']) else 'Microsoft YaHei',kind='font',bundled=False,requirement='System font; install separately, not redistributed')]
    result += [dict(name=n,kind='package',bundled=False,requirement='Installed TeX distribution package') for n in ('geometry','fontspec','xeCJK','xcolor','fontawesome5','graphicx','hyperref')]
    result += [dict(name=f['path'],kind='font',bundled=True,requirement='Bundled font; see source/licenses') for f in r['manifest']['files'] if f['role']=='font']
    keyed={(x['kind'],x['name']):x for x in result}
    keyed.update({(x['kind'],x['name']):x for x in r['manifest']['environment_requirements']})
    return list(keyed.values())


def live_delivery(value):
    return any((f['path'].endswith('/builds/current/resume.pdf') or ('简历成品' in f['path'].split('/') and f['path'].endswith('/resume.pdf'))) for f in value['files'])


def current_export(db, value):
    row = db.execute('SELECT d.delivery_id,d.revision,h.revision FROM deliveries d JOIN resume_heads h USING(resume_id) WHERE d.resume_id=? ORDER BY d.rowid DESC LIMIT 1', (value['resume_id'],)).fetchone()
    return row and row[0] == value['delivery_id'] and row[1] == row[2]


def release_old_exports(db, ws, resume_id):
    head = resumes.read(db, resume_id)
    rows = db.execute('SELECT payload_json FROM deliveries WHERE resume_id=? ORDER BY rowid DESC', (resume_id,)).fetchall()
    for index, row in enumerate(rows):
        value = load(row[0])
        if not live_delivery(value) or (index == 0 and value['revision'] == head['revision']):
            continue
        folder = ws.relative+'/applications/'+head['application_id']+'/deliveries/'+value['delivery_id']
        files = [f for f in value['files'] if f['path'].startswith(folder+'/')]
        # Only the generated guide and optional attachments belong to this export.
        # The live TeX and PDF paths must never participate in cleanup.
        manifest = {'project_root': folder, 'files': [dict(path=f['path'][len(folder)+1:], sha256=f['sha256']) for f in files]}
        from .resources import discard_archive
        discard_archive(ws, manifest)


def read(db,ws,did):
    row=db.execute('SELECT payload_json FROM deliveries WHERE delivery_id=?',(did,)).fetchone()
    if not row: raise Fault('RESOURCE_NOT_FOUND','Delivery not found')
    v=load(row[0])
    if live_delivery(v):
        head = resumes.read(db, v['resume_id'])
        if head['revision'] != v['revision'] or resumes.current(ws, head)[0]['hash'] != v['source_hash']:
            raise Fault('SOURCE_CHANGED', 'Delivery has been superseded by current source')
        builds.valid_pdf(db, ws, v['build_id'], v['pdf_hash'])
        if not current_export(db, v):
            raise Fault('RESOURCE_NOT_FOUND', 'Only the latest export is available')
    for f in v['files']:
        if resumes.file_ref(ws,f['path'])!=f: raise Fault('FILE_CORRUPT','Immutable delivery changed')
    return v


def fence(db,ws,d):
    r=resumes.read(db,d['resume_id'])
    if r['revision']!=d['revision'] or resumes.current(ws,r)[0]['hash']!=r['manifest']['hash']:
        raise Fault('SOURCE_CHANGED','Export source changed')
    b=builds.valid_pdf(db,ws,d['build_id'],d['expected_pdf_hash'])
    if b.get('trial') or b['resume_id']!=r['resume_id'] or b['revision']!=r['revision'] or b['source_hash']!=r['manifest']['hash']:
        raise Fault('ADOPTION_MISMATCH','Export build/source differs')
    if d.get('adoption_ref'):
        g=gen.view_generation(db,r['generation_id'])
        if g['freshness'] or g['status']=='cancelled' or builds.assessment(db,ws,r,b)[0]!='ready':
            raise Fault('REVIEW_INCOMPLETE','Adoption requires current same-version checks')
    return r,b


class Deliveries(Operations):
    def descriptor(self,row):
        d=load(row['manifest_json']); v=d['delivery']
        if row['kind']!='delivery' or row['resource_key']!='workspace' or payload_hash(d['request'])!=row['payload_hash'] or d['stage']!=self.ws.relative+'/.staging/operations/'+row['operation_id']+'/payload' or d['final']!=self.ws.relative+'/applications/'+d['application_id']+'/deliveries/'+v['delivery_id']:
            raise Fault('FILE_CORRUPT','Delivery operation descriptor differs')
        self.ws.paths.managed(self.ws.relative,d['final'],{'applications'})
        return d

    def create(self,req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old=replay(db,req)
            if old:
                release_old_exports(db, self.ws, req['data']['resume_id'])
                return old
            row=db.execute('SELECT operation_id FROM file_operations WHERE request_id=?',(req['request_id'],)).fetchone()
            if row: raise Fault('RECOVERY_REQUIRED','Recover original delivery operation',row[0])
            if not self.ws.status()['ready']: raise Fault('RECOVERY_REQUIRED','Resolve pending operations first')
            d=req['data']; r,b=fence(db,self.ws,d); notes=d['usage_notes']
            state,ph,_=builds.assessment(db,self.ws,r,b)
            if d.get('adoption_ref'):
                source_ref(db,d['adoption_ref'],user=True)
                if state!='ready' or gen.view_generation(db,r['generation_id'])['freshness']: raise Fault('REVIEW_INCOMPLETE','Adoption requires current same-version content/layout checks')
            files=resumes.frozen(self.ws,r['manifest'])
            require(notes['entry_file']==r['main_file'] and set(notes['content_files'])=={n for n in files if n.endswith('.tex') and n!=r['main_file']},'Usage source paths differ')
            require(notes['placeholders']==ph,'Usage placeholders differ')
            declared={(x['kind'],x['name']):x for x in notes['dependencies']}
            require(len(declared)==len(notes['dependencies']),'Duplicate dependency declaration')
            for dependency in dependencies(r):
                entry=declared.get((dependency['kind'],dependency['name']))
                require(entry is not None and entry['bundled']==dependency['bundled'],'Usage omits or mislabels required dependency')
            members = {}
            core = [resumes.file_ref(self.ws, r['work_root']+'/'+name) for name in files]
            core.append(b['published_pdf'])
            if 'markdown' in d['formats']:
                f=d['markdown_source']
                require(resumes.file_ref(self.ws,f['path'])==f,'Markdown bytes differ')
                members['resume.md']=self.ws.paths.checked(f['path']).read_bytes()
            did,oid=new_id('delivery'),new_id('op')
            final=self.ws.relative+'/applications/'+r['application_id']+'/deliveries/'+did
            stage=self.ws.relative+'/.staging/operations/'+oid+'/payload'
            reviews=[x[0] for x in db.execute('SELECT review_id FROM resume_reviews WHERE build_id=?',(b['build_id'],))]
            v=dict(delivery_id=did,status='adopted' if d.get('adoption_ref') else 'preview',fill_status='needs_fill' if ph else 'complete',resume_id=r['resume_id'],revision=r['revision'],source_revision_id=r['source_revision_id'],generation_id=r['generation_id'],build_id=b['build_id'],source_hash=r['manifest']['hash'],pdf_hash=d['expected_pdf_hash'],files=list(core),placeholders=ph,review_ids=reviews,usage_notes=notes,adoption_ref=d.get('adoption_ref'))
            members['README.md']=('\n'.join(['# Job-fit 简历交付', '状态：'+v['status']+' / '+v['fill_status'], '检查：'+state, '源修订：'+r['source_revision_id'], '构建：'+b['build_id'], 'PDF SHA-256：'+v['pdf_hash'], '可编辑源码：'+r['work_root']+'/'+r['main_file'], '最近成功的 PDF：'+b['published_pdf']['path'], *notes['compile_instructions'], '\n使用说明（含依赖、待填写位置与限制）：', '```json',dump(notes),'```'])+'\n').encode()
            for n,raw in members.items():
                path=self.ws.paths.checked(stage+'/'+n); path.parent.mkdir(parents=True,exist_ok=True)
                with open(path,'xb') as out: out.write(raw); out.flush(); os.fsync(out.fileno())
                v['files'].append(dict(path=final+'/'+n,sha256=digest(raw),bytes=len(raw)))
            validate(v,'Delivery')
            manifest=resumes.manifest(final,None,[],members)
            desc=dict(live_files=True,request=req,application_id=r['application_id'],delivery=v,stage=stage,final=final,backup=dict(manifest=manifest))
            with transaction(db): db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(oid,req['request_id'],payload_hash(req),'delivery','workspace','staging',dump(desc),'{}',None,None,None,now(),now()))
            self.ws.hook('delivery_staged')
            return self.finish(db,oid,self.lease(db,oid))

    def finish(self,db,oid,token,recovery_req=None):
        d=self.descriptor(self.row(db,oid)); v=d['delivery']; final=self.ws.paths.checked(d['final']); stage=self.ws.paths.checked(d['stage'])
        fence(db,self.ws,d['request']['data'])
        folder=final if final.exists() else stage
        expected={f['path'][len(d['final'])+1:]:f for f in v['files'] if f['path'].startswith(d['final']+'/')}
        actual={p.relative_to(folder).as_posix():p.read_bytes() for p in self.ws.paths.walk(folder.relative_to(self.ws.paths.root).as_posix()) if p.is_file()}
        if set(actual)!=set(expected) or any(digest(raw)!=expected[n]['sha256'] or len(raw)!=expected[n]['bytes'] for n,raw in actual.items()): raise Fault('FILE_CORRUPT','Staged delivery bytes differ',oid)
        self.set_state(db,oid,'prepared',d,token); self.ws.hook('delivery_prepared')
        fence(db,self.ws,d['request']['data'])
        if not final.exists(): final.parent.mkdir(parents=True,exist_ok=True); stage.rename(final)
        self.set_state(db,oid,'published',d,token); self.ws.hook('delivery_published')
        fence(db,self.ws,d['request']['data'])
        for f in v['files']:
            if resumes.file_ref(self.ws,f['path'])!=f: raise Fault('FILE_CORRUPT','Delivery changed before registration',oid)
        response=success(d['request'],v)
        with transaction(db):
            db.execute('INSERT INTO deliveries VALUES(?,?,?,?,?)',(v['delivery_id'],v['resume_id'],v['revision'],dump(v),now()))
            db.execute("UPDATE file_operations SET state='registered',updated_at=? WHERE operation_id=?",(now(),oid)); db.execute('DELETE FROM resource_leases WHERE token=?',(token,))
            db.execute('UPDATE workspace_meta SET change_sequence=change_sequence+1')
            receipt(db,d['request'],response)
            if recovery_req: receipt(db,recovery_req,success(recovery_req,self.inspect(oid,db)))
        release_old_exports(db, self.ws, v['resume_id'])
        return response


def dispatch(ws,req):
    if ws.identity(req['workspace_id'])['schema_version']<5: raise Fault('SCHEMA_INCOMPATIBLE','Explicit schema 5 upgrade required')
    if req['command']=='delivery export': return Deliveries(ws).create(req)
    with closing(ws.db(readonly=True)) as db: return success(req,read(db,ws,req['data']['delivery_id']))
