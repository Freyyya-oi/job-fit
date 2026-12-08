"""Versioned TeX sources, evidence maps and recoverable work publication."""
import os
import re
from contextlib import closing, nullcontext
from copy import deepcopy

from . import generation as gen, templates, tex_policy
from .artifacts import evidence_ref, require
from .ingestion_common import dump, load
from .operations import Operations, manifest_hash
from .protocol import Fault, digest, payload_hash, success, validate
from .store import now, receipt, replay, transaction
from .workspace import new_id
from . import resources, resume_quality, wiki
from .paths import output_parent, source_members

SUPPORTED = {'resume '+v for v in ('create','read','patch','checkpoint','check','build','inspect','review','status')} | {'template policy update'}


def file_ref(ws,path):
    raw=ws.paths.checked(path).read_bytes()
    return dict(path=path,sha256=digest(raw),bytes=len(raw))


def output_root(ws, app_id, label):
    label = re.sub(r'[^\w\-]+', '-', label).strip('-')[:32] or '岗位'
    return output_parent(ws) + '/' + label + '-' + app_id[-12:]


def inventory(ws, root, main, requirements):
    files={}
    for p in source_members(ws, root, main):
        name=p.relative_to(ws.paths.checked(root)).as_posix()
        role=templates.member_role(name)
        if not role: raise Fault('POLICY_VIOLATION','Unknown work member: '+name)
        raw=p.read_bytes()
        if len(raw)>20*1024*1024: raise Fault('INVALID_INPUT','Source member too large')
        files[name]=raw
    return manifest(root,main,requirements,files),files


def manifest(root,main,requirements,files):
    # Preserve historical manifest classification (including extension case).
    entries=[dict(path=n,sha256=digest(raw),bytes=len(raw),role='license' if 'license' in n.lower() else templates.SOURCE_ROLES.get('.'+n.rsplit('.',1)[-1],'source')) for n,raw in sorted(files.items())]
    m=dict(manifest_version=1,hash_algorithm='sha256',project_root=root,main_file=main,files=entries,environment_requirements=requirements)
    m['hash']=manifest_hash(m)
    return m


def frozen(ws,m):
    return resources.members(ws,m)[1]


def read(db,rid,revision=None):
    record = gen.version(db,'resume','resume_id',rid,revision)
    record.pop('bindings', None)
    return record


def public(r):
    return {k:r[k] for k in ('resume_id','revision','source_revision_id','generation_id','work_root','manifest','main_file','content_status')}


def current(ws,r):
    return inventory(ws,r['work_root'],r['main_file'],r['manifest']['environment_requirements'])


ANCHOR_BLOCK = re.compile(r'^% jobfit:begin ([A-Za-z0-9_-]+)\r?\n(.*?)^% jobfit:end \1(?=\r?$)', re.M | re.S)


def anchors(files):
    result=[]; ids=set()
    for name,raw in files.items():
        if not name.endswith('.tex') and name != 'resume-style.sty': continue
        text=raw.decode('utf8')
        spans=[]
        for m in ANCHOR_BLOCK.finditer(text):
            aid=m[1]
            if aid in ids: raise Fault('ANCHOR_AMBIGUOUS','Duplicate anchor '+aid)
            ids.add(aid); spans.append((m.start(),m.end()))
            result.append(dict(id=aid,file=name,start_marker='% jobfit:begin '+aid,end_marker='% jobfit:end '+aid,content_hash=digest(m[2].encode())))
        if len(re.findall(r'^% jobfit:(?:begin|end) ',text,re.M))!=2*len(spans):
            raise Fault('ANCHOR_AMBIGUOUS','Unmatched/nested anchor markers')
    return result


def validate_claims(db,g,aa,claims):
    if len({c['id'] for c in claims})!=len(claims): raise Fault('INVALID_INPUT','Duplicate claim')
    ids={a['id'] for a in aa if a['file'].endswith('.tex')}; snap=gen.snapshot(db,g['snapshot_id'])
    for c in claims:
        if c['anchor_id'] not in ids: raise Fault('ANCHOR_NOT_FOUND','Claim anchor missing')
        for e in c['evidence']: evidence_ref(db,snap,e)


def finding(code,message,blocking=True,page=None,origin='rule',anchor=None):
    return dict(id=new_id('finding'),code=code,severity='error' if blocking else 'warning',origin=origin,page=page,bbox=None,anchor_id=anchor,message=message,blocking=blocking)


def check_source(db,ws,r):
    files=frozen(ws,r['manifest']); g=gen.generation(db,r['generation_id']); t=templates.read(db,ws,g['template']['id'],g['template']['revision'])
    findings=[]; ph=[]
    try: tex_policy.check(files,t['policy'])
    except Fault as e: findings.append(finding(e.code,str(e)))
    if r['content_status']=='sample_pending': findings.append(finding('SAMPLE_PENDING','Replace template sample before preview'))
    mapped={c['anchor_id'] for c in r['claims']}
    for a in r['anchors']:
        if a['file'].endswith('.tex') and a['id'] not in mapped and a['id'] not in ('identity','structure'):
            findings.append(finding('UNMAPPED_CONTENT','Anchor requires evidence or semantic review',anchor=a['id']))
    if not r['claims']: findings.append(finding('UNMAPPED_CONTENT','No claims have been mapped'))
    try: validate_claims(db,g,r['anchors'],r['claims'])
    except Fault as e: findings.append(finding(e.code,str(e)))
    for n,raw in files.items():
        if not n.endswith(('.tex','.sty')): continue
        text=raw.decode('utf8')
        for match in re.finditer(r'\[(姓名|联系电话|电话|手机|邮箱|待填写[^\]\r\n]*)\]',tex_policy.strip_comments(text)):
            aid=next((m[1] for m in ANCHOR_BLOCK.finditer(text) if m.start() <= match.start() < m.end()),None)
            ph.append(dict(field=match[1],file=n,anchor_id=aid,label=match[0]))
        for sample in ('林知远','alex.lin','example.com','云栈科技','星湖软件','QueuePilot','TraceLens','Fictional Tech Resume Template','Template Example'):
            if sample in tex_policy.strip_comments(text): findings.append(finding('SAMPLE_RESIDUE','Sample residue: '+sample))
        if n.endswith('.tex'):
            # All user-visible body must be reviewed, even if declared claims are valid.
            rest=ANCHOR_BLOCK.sub('',text)
            if n==r['main_file'] and r'\begin{document}' in rest:
                rest=rest.split(r'\begin{document}',1)[1].split(r'\end{document}',1)[0].replace(r'\input{content-zh.tex}','')
            rest=tex_policy.strip_comments(rest)
            if rest.strip(): findings.append(finding('UNMAPPED_CONTENT','Visible TeX outside stable anchors: '+n))
    snap = gen.snapshot(db, g['snapshot_id'])
    items = wiki.profile(db, snap['profile_revision'])[1] if snap['profile_revision'] else []
    experiences = [wiki.experience(db, e['experience_id'], e['revision']) for e in snap['experience_versions']]
    for code, message, aid in resume_quality.check(files, items, experiences, r['claims']):
        findings.append(finding(code, message, anchor=aid))
    return dict(check_id=new_id('check'),source_hash=r['manifest']['hash'],policy_revision=g['policy_revision'],findings=findings,evidence_status='invalid' if findings else 'pending',placeholders=ph)


class Projects(Operations):
    def descriptor(self,row):
        d=load(row['manifest_json']); r=d['resume']
        base=self.ws.relative+'/applications/'+r['application_id']
        completed = row['state'] == 'registered' and 'completed_hash' in d
        request_hash = d['completed_hash'] if completed else payload_hash(d['request'])
        if row['kind']!='resume_source' or row['resource_key']!='workspace' or request_hash!=row['payload_hash'] or d['stage']!=self.ws.relative+'/.staging/operations/'+row['operation_id']+'/payload' or d['final']!=base+'/revisions/'+r['source_revision_id'] or r['work_root'] not in (base+'/work', output_root(self.ws,r['application_id'],r.get('output_label',''))):
            raise Fault('FILE_CORRUPT','Source operation descriptor mismatch')
        self.ws.paths.managed(self.ws.relative,d['final'],{'applications'})
        return d

    def create(self,req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old=replay(db,req)
            if old:
                completed=db.execute('SELECT operation_id FROM file_operations WHERE request_id=? AND state=\'registered\'',(req['request_id'],)).fetchone()
                if completed: self.cleanup(db,completed[0])
                return old
            pending=db.execute('SELECT operation_id FROM file_operations WHERE request_id=?',(req['request_id'],)).fetchone()
            if pending: raise Fault('RECOVERY_REQUIRED','Inspect and resume source publication',pending[0])
            if not self.ws.status()['ready']: raise Fault('RECOVERY_REQUIRED','Resolve pending operations first')
            c,d=req['command'],req['data']; before=None
            if c=='resume create':
                g=gen.generation(db,d['generation_id'],active=True)
                require(g['template']==d['template'] and g['policy_revision']==d['policy_revision'],'Template differs from generation')
                if db.execute('SELECT 1 FROM resume_heads WHERE application_id=?',(g['application']['id'],)).fetchone():
                    raise Fault('CHANGE_CONFLICT','Application already has a work project; read it instead')
                t=templates.read(db,self.ws,d['template']['id'],d['template']['revision'])
                files=frozen(self.ws,t['manifest'])
                application = gen.application(db, g['application'])
                label = '-'.join(application['identity'][k]['value'] for k in ('company', 'product'))
                root = output_root(self.ws, application['application_id'], label)
                if self.ws.paths.checked(root).exists(): raise Fault('SOURCE_CHANGED','Existing unmanaged work is preserved')
                r=dict(resume_id=new_id('resume'),revision=1,generation_id=g['generation_id'],application_id=g['application']['id'],work_root=root,output_label=label,main_file=t['main_file'],content_status='sample_pending',anchors=anchors(files),claims=[])
                requirements=t['manifest']['environment_requirements']
            else:
                r=deepcopy(read(db,d['resume_id']))
                if r['revision']!=d['expected_revision']: raise Fault('VERSION_CONFLICT','Resume head changed')
                before,files=current(self.ws,r)
                before_files=dict(files)
                expected=d.get('expected_manifest_hash',d.get('observed_manifest_hash'))
                if before['hash']!=expected: raise Fault('SOURCE_CHANGED','Work changed since read')
                if c=='resume patch' and before['hash']!=r['manifest']['hash']: raise Fault('SOURCE_CHANGED','Checkpoint external edits before patching')
                g=gen.generation(db,r['generation_id'],active=True)
                if c=='resume patch':
                    from . import modifications
                    if d.get('plan_selection'): modifications.selection(db,self.ws,r,d['plan_selection'],d['edits'])
                    if d.get('adopt_generation'):
                        g=modifications.adopt(db,r,d['adopt_generation'])
                        r['generation_id']=g['generation_id']
                        r['mutation_ids']=sorted(set(r.get('mutation_ids',[]))|set(d['adopt_generation']['mutation_ids']))
                    files=apply_edits(self.ws,r,files,d['edits'])
                    cp=d.get('claims_patch',dict(upsert=[],remove_ids=[]))
                    claims={x['id']:x for x in r['claims'] if x['id'] not in cp['remove_ids']}
                    for x in cp['upsert']: claims[x['id']]=x
                    r['claims']=list(claims.values())
                    t=templates.read(db,self.ws,g['template']['id'],g['template']['revision'])
                    tex_policy.check(files,t['policy'])
                    r['content_status']='edited'
                else:
                    # Preserve user bytes even if unsupported; cannot build/review them as valid.
                    r['claims']=[]
                    r['content_status']='edited'
                r['anchors']=anchors(files); validate_claims(db,g,r['anchors'],r['claims'])
                r['revision']+=1; requirements=r['manifest']['environment_requirements']
            oid=new_id('op'); r['source_revision_id']=new_id('src')
            final=self.ws.relative+'/applications/'+r['application_id']+'/revisions/'+r['source_revision_id']
            r['manifest']=manifest(final,r['main_file'],requirements,files)
            r["latest_only"] = True
            desc=dict(request=req,resume=r,before=before,stage=self.ws.relative+'/.staging/operations/'+oid+'/payload',final=final,backup=dict(manifest=r['manifest']))
            if before:
                desc['before_root']=desc['stage'].rsplit('/',1)[0]+'/before'
                resources.write_archive(self.ws,{**before,'project_root':desc['before_root']},before_files)
            # Stage complete payload before ledger. Orphans remain in .staging; no work publication yet.
            resources.write_archive(self.ws,{**r['manifest'],'project_root':desc['stage']},files)
            with transaction(db):
                db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(oid,req['request_id'],payload_hash(req),'resume_source','workspace','staging',dump(desc),'{}',None,None,None,now(),now()))
            self.ws.hook('source_project_staged')
            return self.finish(db,oid,self.lease(db,oid))

    def cleanup(self,db,oid):
        d=self.descriptor(self.row(db,oid))
        if self.row(db,oid)['state'] != 'registered':
            return
        if d['resume'].get('latest_only'):
            resources.discard_archive(self.ws, d['backup']['manifest'])
            from .builds import release_superseded_pdfs
            release_superseded_pdfs(db, self.ws, d['resume']['resume_id'])
            if db.execute('PRAGMA user_version').fetchone()[0] >= 5:
                from .deliveries import release_old_exports
                release_old_exports(db, self.ws, d['resume']['resume_id'])
        if d.get('before_root'):
            resources.discard_archive(self.ws,{**d['before'],'project_root':d['before_root']})

        if d['resume'].get('latest_only'):
            # Recovery no longer needs the patch text once publication succeeds.
            if 'request' in d:
                d['completed_hash'] = payload_hash(d.pop('request'))
                db.execute('UPDATE file_operations SET manifest_json=? WHERE operation_id=?', (dump(d), oid))
            self.journal(db, oid)

    def rollback(self,db,oid,d):
        r=d['resume']; work=self.ws.paths.checked(r['work_root'])
        before=d.get('before')
        if before:
            if d.get('before_root'):
                restore=frozen(self.ws,{**before,'project_root':d['before_root']})
            else:
                prior=read(db,r['resume_id'],r['revision']-1)
                if prior['manifest']['hash']!=before['hash']:
                    raise Fault('RECOVERY_REQUIRED','No verified pre-operation source; quarantine for manual recovery',oid)
                restore=frozen(self.ws,prior['manifest'])
        else: restore={}
        after={f['path']:f['sha256'] for f in r['manifest']['files']}
        actual={p.relative_to(work).as_posix():digest(p.read_bytes()) for p in source_members(self.ws,r['work_root'],r['main_file'])} if work.exists() else {}
        expected={n:digest(raw) for n,raw in restore.items()}
        for n in set(actual)|set(expected):
            if n not in after and n not in expected or actual.get(n) not in (expected.get(n),after.get(n)) or (n in expected and n not in actual):
                raise Fault('SOURCE_CHANGED','External work edit preserved; rollback refused',oid)
        for n in sorted(set(actual)|set(expected)):
            p=self.ws.paths.checked(r['work_root']+'/'+n)
            observed=actual.get(n)
            if (digest(p.read_bytes()) if p.exists() else None)!=observed:
                raise Fault('SOURCE_CHANGED','Concurrent work edit preserved',oid)
            if n in restore:
                if observed==expected[n]: continue
                temp=self.ws.paths.checked(self.ws.relative+'/.staging/operations/'+oid+'/rollback.tmp')
                temp.write_bytes(restore[n]); os.replace(temp,p)
            elif p.exists(): p.unlink()
            self.ws.hook('source_project_rollback_member')
        if not before and work.exists():
            for folder in sorted((p for p in self.ws.paths.walk(r['work_root']) if p.is_dir()),key=lambda p:len(p.parts),reverse=True): folder.rmdir()
            work.rmdir()
        super().rollback(db,oid,d)

    def finish(self,db,oid,token,recovery_req=None):
        d=self.descriptor(self.row(db,oid)); r=d['resume']; m=r['manifest']
        final=self.ws.paths.checked(d['final']); stage=self.ws.paths.checked(d['stage'])
        if not final.exists():
            staged={**m,'project_root':d['stage']}; frozen(self.ws,staged)
            final.parent.mkdir(parents=True,exist_ok=True); stage.rename(final)
        files=frozen(self.ws,m)
        self.set_state(db,oid,'prepared',d,token); self.ws.hook('source_project_prepared')
        before={f['path']:f['sha256'] for f in (d['before'] or {}).get('files',[])}
        work=self.ws.paths.checked(r['work_root'])
        actual={p.relative_to(work).as_posix():digest(p.read_bytes()) for p in source_members(self.ws,r['work_root'],r['main_file'])} if work.exists() else {}
        if set(actual)-set(files): raise Fault('SOURCE_CHANGED','Unknown work files preserved',oid)
        # Each current member must be exactly pre-operation or post-operation bytes.
        for name in set(actual)|set(before):
            if actual.get(name) not in (before.get(name),digest(files[name])) or (name in before and name not in actual):
                raise Fault('SOURCE_CHANGED','Work changed during publication; preserve edits',oid)
        for name,raw in files.items():
            p=self.ws.paths.checked(r['work_root']+'/'+name)
            if p.exists() and digest(p.read_bytes())==digest(raw): continue
            p.parent.mkdir(parents=True,exist_ok=True)
            temp=self.ws.paths.checked(self.ws.relative+'/.staging/operations/'+oid+'/replace.tmp')
            with open(temp,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
            expected=actual.get(name)
            if (digest(p.read_bytes()) if p.exists() else None)!=expected: raise Fault('SOURCE_CHANGED','Concurrent user edit preserved',oid)
            os.replace(temp,p); self.ws.hook('source_project_member')
        if current(self.ws,r)[0]['hash']!=m['hash']: raise Fault('SOURCE_CHANGED','Published work differs',oid)
        self.set_state(db,oid,'published',d,token); self.ws.hook('source_project_published')
        c=d['request']['command']
        previous=read(db,r['resume_id'],r['revision']-1) if r['revision']>1 else None
        old_anchors={a['id']:a for a in previous['anchors']} if previous else {}
        new_anchors={a['id']:a for a in r['anchors']}
        affected=sorted(k for k in old_anchors.keys()|new_anchors.keys() if old_anchors.get(k)!=new_anchors.get(k))
        if r.get('latest_only'):
            r['manifest'] = {**m, 'project_root': r['work_root']}
        result=public(r) if c=='resume create' else dict(resume=public(r),evidence_review='pending',**({'affected_anchor_ids':affected} if c=='resume patch' else {'changed_files':[f['path'] for f in m['files'] if before.get(f['path'])!=f['sha256']]}))
        response=success(d['request'],result); validate(response,c.replace(' ','_')+'_response')
        with transaction(db):
            head=db.execute('SELECT revision FROM resume_heads WHERE resume_id=?',(r['resume_id'],)).fetchone()
            if (head[0] if head else 0)!=r['revision']-1: raise Fault('VERSION_CONFLICT','Resume head changed',oid)
            db.execute('INSERT INTO resume_versions VALUES(?,?,?,?,?,?,?)',(r['resume_id'],r['revision'],r['application_id'],r['generation_id'],r['source_revision_id'],dump(r),now()))
            db.execute('INSERT INTO resume_heads VALUES(?,?,?) ON CONFLICT(resume_id) DO UPDATE SET revision=excluded.revision',(r['resume_id'],r['revision'],r['application_id']))
            db.execute("UPDATE file_operations SET state='registered',updated_at=? WHERE operation_id=?",(now(),oid))
            db.execute('DELETE FROM resource_leases WHERE token=?',(token,)); db.execute('UPDATE workspace_meta SET change_sequence=change_sequence+1')
            receipt(db,d['request'],response)
            if recovery_req: receipt(db,recovery_req,success(recovery_req,self.inspect(oid,db)))
            self.ws.hook('source_project_transaction')
        self.cleanup(db,oid)
        return response



def apply_edits(ws,r,files,edits):
    original=dict(files)
    for e in edits:
        if e['op']=='replace_anchor':
            a=next((a for a in r['anchors'] if a['id']==e['anchor_id']),None)
            if not a: raise Fault('ANCHOR_NOT_FOUND','Anchor not found')
            name=a['file']; text=files[name].decode('utf8')
            matches=[m for m in ANCHOR_BLOCK.finditer(text) if m[1] == a['id']]
            if len(matches)!=1: raise Fault('ANCHOR_AMBIGUOUS','Anchor is ambiguous')
            m=matches[0]
            if digest(m[2].encode())!=e['expected_text_hash']: raise Fault('SOURCE_CHANGED','Anchor changed')
            files[name]=(text[:m.start(2)]+e['new_tex']+text[m.end(2):]).encode()
        else:
            name=e['file']; ws.paths.checked(r['work_root']+'/'+name)
            if e['op']=='create_file':
                if name in files: raise Fault('CHANGE_CONFLICT','File exists')
                if not name.endswith('.tex'): raise Fault('POLICY_VIOLATION','Only UTF-8 TeX creation supported')
                files[name]=e['text'].encode()
            else:
                if name not in files: raise Fault('FILE_MISSING','Edit file missing')
                if digest(original[name])!=e['expected_file_hash']: raise Fault('SOURCE_CHANGED','File hash differs')
                text=files[name].decode('utf8')
                if text.count(e['old_text'])!=1: raise Fault('ANCHOR_AMBIGUOUS','Exact replacement must match once')
                files[name]=text.replace(e['old_text'],e['new_text']).encode()
    return files


def dispatch(ws,req):
    if ws.identity(req['workspace_id'])['schema_version']<4: raise Fault('SCHEMA_INCOMPATIBLE','Explicit schema 4 upgrade required')
    c,d=req['command'],req['data']
    if c in ('resume create','resume patch','resume checkpoint'): return Projects(ws).create(req)
    from . import builds
    if c=='resume build': return builds.Builds(ws).create(req)
    read_only=c in ('resume read','resume status')
    with (nullcontext() if read_only else ws.gate()), closing(ws.db(readonly=read_only)) as db, transaction(db, write=not read_only):
        if req.get('request_id'):
            old=replay(db,req)
            if old: return old
        if c=='template policy update':
            t=templates.read(db,ws,d['template_id'])
            if t['revision']!=d['expected_revision']: raise Fault('VERSION_CONFLICT','Template changed')
            tex_policy.validate_policy(d['policy'])
            t=deepcopy(t); t['revision']+=1; t['policy_revision']=t['revision']; t['policy']=d['policy']
            name=db.execute('SELECT display_name FROM template_versions WHERE template_id=? AND revision=?',(d['template_id'],d['expected_revision'])).fetchone()[0]
            db.execute('INSERT INTO template_versions VALUES(?,?,?,?,?)',(d['template_id'],t['revision'],dump(t),name,now()))
            db.execute('UPDATE template_heads SET revision=? WHERE template_id=?',(t['revision'],d['template_id']))
            result={k:t[k] for k in ('template_id','revision','policy_revision')}
        elif c=='resume read':
            r=read(db,d['resume_id'],d.get('revision'))
            if r.get('latest_only') and 'revision' in d and r['revision'] != read(db,d['resume_id'])['revision']:
                raise Fault('RESOURCE_NOT_FOUND', 'Only the current resume source is retained')
            m,files=(r['manifest'],frozen(ws,r['manifest'])) if 'revision' in d else current(ws,r)
            selected=d.get('files',[]); aa=anchors(files)
            if d.get('anchors'): selected=list(set(selected)|{a['file'] for a in aa if a['id'] in d['anchors']})
            rr=public(r); rr['manifest']=m
            result=dict(resume=rr,claims=r['claims'],files=[dict(path=n,text=files[n].decode('utf8'),sha256=digest(files[n])) for n in selected if n in files],anchors=aa,external_changes=m['hash']!=r['manifest']['hash'])
        elif c=='resume check':
            r=read(db,d['resume_id'],d['revision']); require(r['generation_id']==d['generation_id'],'Check generation differs')
            result=check_source(db,ws,r)
            db.execute('INSERT INTO resume_checks VALUES(?,?,?,?,?)',(result['check_id'],r['resume_id'],r['revision'],dump(result),now()))
        elif c=='resume inspect': result=builds.inspect(db,ws,d)
        elif c=='resume review': result=builds.review(db,ws,d)
        else: result=builds.status(db,ws,read(db,d['resume_id']))
        response=success(req,result); validate(response,c.replace(' ','_')+'_response')
        if c not in ('resume read','resume status'): receipt(db,req,response)
        return response
