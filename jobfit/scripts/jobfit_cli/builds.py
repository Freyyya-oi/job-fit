"""Serialized frozen builds and hash-bound, all-page review gates."""
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path

from . import generation as gen, templates, tex_policy
from .ingestion_common import dump, load
from .operations import Operations
from .protocol import Fault, digest, payload_hash, success, validate
from .store import now, receipt, replay, transaction
from .workspace import new_id
from . import resources
from .resumes import read, current, frozen, check_source, finding, file_ref, manifest

TIMEOUT=45


def scratch_dir(ws, prefix):
    folder = ws.paths.checked(ws.relative+'/.staging/'+new_id(prefix)[:18])
    folder.mkdir()
    return folder


def runtime_env(folder):
    env=os.environ.copy()
    for key in ('TEMP','TMP','TMPDIR','TEXMFOUTPUT','MIKTEX_LOG_DIR','XDG_CACHE_HOME'):
        env[key]=str(folder)
    workspace=next((p for p in (folder,*folder.parents) if (p/'workspace.json').is_file()),None)
    logdir=(workspace/'.staging'/('runtime-'+digest(str(folder).encode()).split(':')[1][:12])) if workspace else folder
    logdir.mkdir(parents=True,exist_ok=True)
    env['MIKTEX_CORE_USERLOGDIRECTORY']=str(logdir)
    env.update(openin_any='p',openout_any='p',shell_escape='f',MIKTEX_ENABLE_INSTALLER='0')
    return env


def run_engine(folder,main):
    engine=shutil.which('xelatex')
    if not engine: return 'RUNTIME_UNAVAILABLE','XeLaTeX not found',[]
    runtime_flags=['--miktex-disable-maintenance','--miktex-disable-diagnose'] if 'miktex' in engine.lower() else []
    try:
        probe=subprocess.run([engine,*runtime_flags,'--version'],cwd=str(folder),env=runtime_env(folder),capture_output=True,timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 'RUNTIME_UNAVAILABLE', 'Cannot start XeLaTeX: '+str(exc), []
    if probe.returncode:
        return 'RUNTIME_UNAVAILABLE', probe.stderr.decode(errors='replace'), []
    version=probe.stdout.decode(errors='replace')
    cmd=[engine,'-no-shell-escape','-interaction=nonstopmode','-halt-on-error','-file-line-error','-recorder','-jobname=resume','-output-directory=.']
    if 'MiKTeX' in version:
        cmd.extend(['--disable-installer','--miktex-disable-maintenance','--miktex-disable-diagnose','--dont-parse-first-line'])
    else: cmd.append('-no-parse-first-line')
    cmd.append(main)
    transcript='Runtime: '+version+'\nCommand: '+repr(cmd)+'\n'
    try:
        result=subprocess.run(cmd,cwd=str(folder),env=runtime_env(folder),capture_output=True,timeout=TIMEOUT)
        transcript+=result.stdout.decode('utf8',errors='replace')+result.stderr.decode('utf8',errors='replace')
    except subprocess.TimeoutExpired as exc:
        return 'BUILD_TIMEOUT',transcript+(exc.stdout or b'').decode('utf8',errors='replace'),[]
    except OSError as exc:
        return 'RUNTIME_UNAVAILABLE',transcript+str(exc),[]
    log=folder/'resume.log'
    if log.exists(): transcript+='\n'+log.read_text(encoding='utf8',errors='replace')
    code=None
    if result.returncode or not (folder/'resume.pdf').is_file():
        code='FONT_MISSING' if re.search(r'font.*(?:cannot be|not found)|font-not-found',transcript,re.I) else ('PACKAGE_MISSING' if re.search(r"File .+\.sty.+not found",transcript) else 'TEX_ERROR')
        if re.search(r'access (?:is )?denied|permission denied|拒绝访问', transcript, re.I):
            code='RUNTIME_UNAVAILABLE'
    diagnostics=[]
    for marker in ('Missing character:','Overfull \\hbox','Overfull \\vbox'):
        if marker in transcript: diagnostics.append(finding('MISSING_GLYPH' if marker.startswith('Missing') else 'OVERFLOW',marker,origin='compiler'))
    return code,transcript,diagnostics


class Builds(Operations):
    def rollback(self,db,oid,d):
        if d['request']['data'].get('trial'):
            return super().rollback(db,oid,d)
        target=self.ws.paths.checked(self.publication(db, d))
        previous=d.get('previous'); old=previous.get('published_pdf') if previous else None
        saved=d.get('prepared_result',{}); new=saved.get('pdf')
        observed=digest(target.read_bytes()) if target.exists() else None
        if observed==(old['sha256'] if old else None): return super().rollback(db,oid,d)
        if not new or observed!=new['sha256']:
            raise Fault('SOURCE_CHANGED','External current PDF edit preserved',oid)
        if old:
            raw=self.ws.paths.checked(d['final']+'/previous.pdf' if previous.get('latest_only') else previous['pdf']['path']).read_bytes()
            if digest(raw)!=old['sha256']: raise Fault('FILE_CORRUPT','Previous PDF changed',oid)
            temp=self.ws.paths.checked(d['final']+'/rollback.tmp');temp.write_bytes(raw);os.replace(temp,target)
        else: target.unlink()
        super().rollback(db,oid,d)

    def publication(self, db, descriptor):
        resume = read(db, descriptor['request']['data']['resume_id'])
        if resume.get('output_label'):
            return resume['work_root'] + '/resume.pdf'
        return self.ws.relative + '/applications/' + resume['application_id'] + '/builds/current/resume.pdf'

    def descriptor(self,row):
        d=load(row['manifest_json'])
        if row['kind']!='resume_build' or payload_hash(d['request'])!=row['payload_hash'] or d['stage']!=self.ws.relative+'/.staging/operations/'+row['operation_id']+'/payload' or d['final']!=self.ws.relative+'/applications/'+d['application_id']+'/builds/'+d['build_id']:
            raise Fault('FILE_CORRUPT','Build operation descriptor mismatch')
        return d

    def create(self,req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old=replay(db,req)
            if old:
                b=get_build(db,old['data']['build_id'])
                self.cleanup(db, b)
                return old
            pending=db.execute('SELECT operation_id FROM file_operations WHERE request_id=?',(req['request_id'],)).fetchone()
            if pending: raise Fault('RECOVERY_REQUIRED','Inspect and recover interrupted build',pending[0])
            if not self.ws.status()['ready']: raise Fault('RECOVERY_REQUIRED','Resolve pending operations first')
            d=req['data']; r=read(db,d['resume_id'],d['revision']); head=read(db,d['resume_id'])
            if head['revision']!=r['revision'] or current(self.ws,r)[0]['hash']!=d['expected_manifest_hash'] or r['manifest']['hash']!=d['expected_manifest_hash']:
                raise Fault('SOURCE_CHANGED','Build requires current frozen work')
            if d.get('trial'):
                from .modifications import selection
                selection(db,self.ws,r,d['trial'],d['trial']['edits'],trial=True)
            g=gen.generation(db,r['generation_id'],active=True)
            if g['policy_revision']!=d['policy_revision']: raise Fault('REFERENCE_MISMATCH','Build policy differs')
            t=templates.read(db,self.ws,g['template']['id'],g['template']['revision'])
            files = frozen(self.ws,r['manifest'])
            if d.get('trial'):
                from .resumes import apply_edits
                files = apply_edits(self.ws,r,files,d['trial']['edits'])
            tex_policy.check(files,t['policy'])
            oid,bid=new_id('op'),new_id('build')
            prior=db.execute('SELECT build_id FROM resume_current WHERE resume_id=?',(r['resume_id'],)).fetchone()
            previous=get_build(db,prior[0]) if prior else None
            desc=dict(request=req,build_id=bid,application_id=r['application_id'],previous=previous,stage=self.ws.relative+'/.staging/operations/'+oid+'/payload',final=self.ws.relative+'/applications/'+r['application_id']+'/builds/'+bid,backup=None)
            with transaction(db): db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(oid,req['request_id'],payload_hash(req),'resume_build','workspace','staging',dump(desc),'{}',None,None,None,now(),now()))
            self.ws.hook('build_staged')
            return self.finish(db,oid,self.lease(db,oid))

    def finish(self,db,oid,token,recovery_req=None):
        d=self.descriptor(self.row(db,oid)); inp=d['request']['data']; r=read(db,inp['resume_id'],inp['revision'])
        folder=self.ws.paths.checked(d['final']); folder.mkdir(parents=True,exist_ok=True)
        result_file=self.ws.paths.checked(d['final']+'/result.json')
        if not result_file.exists() and d.get('prepared_result'):
            temp=self.ws.paths.checked(d['final']+'/result.tmp')
            temp.write_text(dump(d['prepared_result']),encoding='utf8'); os.replace(temp,result_file)
        if result_file.exists():
            saved=load(result_file.read_text(encoding='utf8'))
            # Recovery trusts only ledgered prepared hashes, never an unregistered result.
            if d.get('prepared_hash')!=digest(result_file.read_bytes()): raise Fault('FILE_CORRUPT','Build recovery result differs',oid)
        else:
            # External tools receive a shallow ordinary cwd, even for old long application IDs.
            builddir = scratch_dir(self.ws, 'b')
            root=d['final']+'/out'
            if self.ws.paths.checked(root).exists():
                root=d['final']+'/'+builddir.name
            scratch=builddir.relative_to(self.ws.paths.root).as_posix()
            g=gen.generation(db,r['generation_id']); t=templates.read(db,self.ws,g['template']['id'],g['template']['revision'])
            files=frozen(self.ws,r['manifest'])
            if inp.get('trial'):
                from .resumes import apply_edits
                files=apply_edits(self.ws,r,files,inp['trial']['edits'])
            tex_policy.check(files,t['policy'])
            for name,raw in files.items():
                p=self.ws.paths.checked(scratch+'/'+name); p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw)
            code,log,diagnostics=run_engine(builddir,r['main_file'])
            (builddir/'compiler.txt').write_text(log,encoding='utf8')
            if code: diagnostics.append(finding(code,'Compilation failed; see preserved compiler log',origin='compiler'))
            # .fls is an audit trail, not the execution boundary.
            inputs=[]
            if (builddir/'resume.fls').exists():
                inputs=[line[6:] for line in (builddir/'resume.fls').read_text(encoding='utf8',errors='replace').splitlines() if line.startswith('INPUT ')]
            # The compiler directory is private scratch. Keep only diagnostics and
            # a successful PDF needed for publication or rollback.
            keep = {builddir/'compiler.txt'}
            if not code:
                keep.add(builddir/'resume.pdf')
            for member in sorted(self.ws.paths.walk(scratch), key=lambda p: len(p.parts), reverse=True):
                if member.is_dir():
                    member.rmdir()
                elif member not in keep:
                    member.unlink()
            builddir.rename(self.ws.paths.checked(root))
            saved=dict(build_id=d['build_id'],resume_id=r['resume_id'],revision=r['revision'],source_hash=r['manifest']['hash'],status='failed' if code else 'succeeded',pdf=file_ref(self.ws,root+'/resume.pdf') if not code else None,log=file_ref(self.ws,root+'/compiler.txt'),diagnostics=diagnostics,root=root,runtime_inputs=sorted(set(inputs)),latest_only=True,limits=['reviewed_template_adapter_only','trusted_installed_TeX_packages_and_system_fonts','no_arbitrary_untrusted_templates'])
            if inp.get('trial'): saved['trial']=inp['trial']
            # Ledger stores the result before file write, so an interrupted write can be diagnosed.
            d['prepared_hash']=digest(dump(saved).encode()); d['prepared_result']=saved
            self.set_state(db,oid,'prepared',d,token)
            temp=self.ws.paths.checked(d['final']+'/result.tmp')
            temp.write_text(dump(saved),encoding='utf8'); os.replace(temp,result_file)
        for key in ('pdf','log'):
            if saved[key] and file_ref(self.ws,saved[key]['path'])!=saved[key]: raise Fault('FILE_CORRUPT','Build output changed',oid)
        self.ws.hook('build_compiled')
        stale=read(db,r['resume_id'])['revision']!=r['revision'] or current(self.ws,r)[0]['hash']!=r['manifest']['hash']
        pdf=None
        if saved['status']=='succeeded' and not stale and not inp.get('trial'):
            publication=self.publication(db, d)
            target=self.ws.paths.checked(publication); target.parent.mkdir(parents=True,exist_ok=True)
            previous = d.get('previous')
            if target.exists():
                allowed = {saved['pdf']['sha256']} if d.get('publication_started') or not r.get('output_label') else set()
                if previous:
                    allowed.add(previous['published_pdf']['sha256'])
                if digest(target.read_bytes()) not in allowed:
                    raise Fault('SOURCE_CHANGED', 'Existing PDF was edited outside Job-fit', oid)
            if previous and previous.get('latest_only'):
                backup = self.ws.paths.checked(d['final']+'/previous.pdf')
                if not backup.exists():
                    raw = target.read_bytes()
                    if digest(raw) != previous['published_pdf']['sha256']:
                        raise Fault('SOURCE_CHANGED', 'Previous PDF changed before publication', oid)
                    resources.atomic(self.ws, d['final']+'/previous.pdf', raw)
            if not d.get('publication_started'):
                d['publication_started'] = True
                self.set_state(db,oid,'prepared',d,token)
            temp=self.ws.paths.checked(d['final']+'/publish.tmp'); temp.write_bytes(self.ws.paths.checked(saved['pdf']['path']).read_bytes())
            os.replace(temp,target); pdf=file_ref(self.ws,publication)
        self.ws.hook('build_published')
        stale=stale or current(self.ws,r)[0]['hash']!=r['manifest']['hash']
        if stale:
            previous=d.get('previous')
            if previous and previous.get('published_pdf'):
                old_target=self.ws.paths.checked(previous['published_pdf']['path'])
                if old_target.exists() and saved['pdf'] and digest(old_target.read_bytes())==saved['pdf']['sha256']:
                    temp=self.ws.paths.checked(d['final']+'/restore.tmp')
                    old_raw=self.ws.paths.checked(d['final']+'/previous.pdf' if previous.get('latest_only') else previous['pdf']['path']).read_bytes()
                    if digest(old_raw)!=previous['pdf']['sha256']: raise Fault('FILE_CORRUPT','Prior PDF bytes changed',oid)
                    temp.write_bytes(old_raw); os.replace(temp,old_target)
            elif not previous and saved['pdf'] and not inp.get('trial'):
                # Recovery may resume after publication, with only the staged hash.
                target = self.ws.paths.checked(self.publication(db, d))
                if target.is_file() and digest(target.read_bytes()) == saved['pdf']['sha256']:
                    target.unlink()
            pdf=None
        if inp.get('trial') and saved['status']=='succeeded' and not stale: pdf=saved['pdf']
        output=dict(build_id=d['build_id'],status=saved['status'],source_hash=saved['source_hash'],current_pdf=pdf,log=saved['log'],diagnostics=saved['diagnostics'],stale=stale)
        if inp.get('trial'):
            output['trial_pdf']=pdf; output['current_pdf']=None
        response=success(d['request'],output); validate(response,'resume_build_response')
        with transaction(db):
            db.execute('INSERT INTO resume_builds VALUES(?,?,?,?,?)',(d['build_id'],r['resume_id'],r['revision'],dump({**saved,'published_pdf':pdf}),now()))
            if pdf and not inp.get('trial'): db.execute('INSERT INTO resume_current VALUES(?,?) ON CONFLICT(resume_id) DO UPDATE SET build_id=excluded.build_id',(r['resume_id'],d['build_id']))
            db.execute("UPDATE file_operations SET state='registered',updated_at=? WHERE operation_id=?",(now(),oid)); db.execute('DELETE FROM resource_leases WHERE token=?',(token,))
            receipt(db,d['request'],response)
            if recovery_req: receipt(db,recovery_req,success(recovery_req,self.inspect(oid,db)))
            self.ws.hook('build_transaction')
        self.cleanup(db, saved)
        return response

    def cleanup(self, db, saved):
        if not saved.get('latest_only'):
            resources.release_build(self.ws, saved)
            return
        release_superseded_pdfs(db, self.ws, saved['resume_id'])
        row = db.execute("SELECT manifest_json FROM file_operations WHERE kind='resume_build' AND json_extract(manifest_json,'$.build_id')=?", (saved['build_id'],)).fetchone()
        descriptor = load(row[0])
        previous = descriptor.get('previous')
        if previous and previous.get('latest_only'):
            remove_output(self.ws, {**previous['published_pdf'], 'path': descriptor['final']+'/previous.pdf'})


def release_superseded_pdfs(db, ws, resume_id):
    head = read(db, resume_id)
    active = db.execute('SELECT build_id FROM resume_current WHERE resume_id=?', (resume_id,)).fetchone()
    for row in db.execute('SELECT payload_json FROM resume_builds WHERE resume_id=?', (resume_id,)):
        build = load(row[0])
        if not build.get('latest_only') or not build['pdf']:
            continue
        if active and build['build_id'] == active[0]:
            remove_output(ws, build['pdf'])
            continue
        if build.get('trial') and build['revision'] == head['revision']:
            continue
        for item in db.execute('SELECT payload_json FROM resume_inspections WHERE build_id=?', (build['build_id'],)):
            inspection = load(item[0])
            for page in inspection['pages']:
                remove_output(ws, page['render'])
        remove_output(ws, build['pdf'])


def remove_output(ws, ref):
    target = ws.paths.checked(ref['path'])
    if target.exists():
        if file_ref(ws, ref['path']) != ref:
            raise Fault('SOURCE_CHANGED', 'Modified build output preserved')
        target.unlink()



def get_build(db,bid):
    row=db.execute('SELECT payload_json FROM resume_builds WHERE build_id=?',(bid,)).fetchone()
    if not row: raise Fault('RESOURCE_NOT_FOUND','Build not found')
    return load(row[0])


def valid_pdf(db,ws,bid,expected):
    b=get_build(db,bid)
    if b.get('trial'):
        if not b['published_pdf'] or b['published_pdf']['sha256']!=expected or not ws.paths.checked(b['published_pdf']['path']).is_file() or file_ref(ws,b['published_pdf']['path'])!=b['published_pdf']: raise Fault('PDF_SUPERSEDED','Trial PDF changed')
        return b
    row=db.execute('SELECT build_id FROM resume_current WHERE resume_id=?',(b['resume_id'],)).fetchone()
    if not row or row[0]!=bid or not b['published_pdf'] or b['published_pdf']['sha256']!=expected:
        raise Fault('PDF_SUPERSEDED','Build is not the current PDF')
    if file_ref(ws,b['published_pdf']['path'])!=b['published_pdf']: raise Fault('PDF_SUPERSEDED','Published PDF hash changed')
    return b


def page_decision(count,ratio,uncertain=False):
    if count>2: return 'too_many_pages'
    if count==2:
        if uncertain or ratio is None: return 'coverage_uncertain'
        if not ratio>2/3: return 'second_page_underfilled'
    return None


def inspect(db,ws,d):
    b=valid_pdf(db,ws,d['build_id'],d['expected_pdf_hash'])
    r=read(db,b['resume_id'],b['revision']); g=gen.generation(db,r['generation_id']); t=templates.read(db,ws,g['template']['id'],g['template']['revision'])
    renderer=shutil.which('pdftoppm'); extractor=shutil.which('pdftotext')
    if not renderer or not extractor: raise Fault('RUNTIME_UNAVAILABLE','Poppler pdftoppm and pdftotext required')
    folder = scratch_dir(ws, 'p')
    final = ws.paths.checked(b['root'].rsplit('/', 1)[0]+'/'+folder.name)
    pdf=ws.paths.checked(b['published_pdf']['path'])
    try:
        for cmd in ([renderer,'-scale-to','1400','-png',os.fspath(pdf),'page'],[extractor,'-bbox-layout',os.fspath(pdf),'text.html']):
            try:
                out=subprocess.run(cmd,cwd=str(folder),capture_output=True,timeout=TIMEOUT,env=runtime_env(folder))
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise Fault('RUNTIME_UNAVAILABLE','Cannot run PDF inspection: '+str(exc)) from exc
            if out.returncode:
                (folder/'render-error.txt').write_bytes(out.stderr)
                raise Fault('RUNTIME_UNAVAILABLE','PDF inspection command failed: '+Path(cmd[0]).name)
    except Exception as exc:
        retained=final.relative_to(ws.paths.root).as_posix()
        (folder/'inspection-failure.json').write_text(dump(dict(build_id=b['build_id'],pdf_hash=d['expected_pdf_hash'],status='failed',error_type=type(exc).__name__,message=str(exc),retained_root=retained)),encoding='utf8')
        folder.rename(final)
        raise Fault(getattr(exc,'code','RUNTIME_UNAVAILABLE'),'PDF inspection failed; diagnostics retained at '+retained) from exc
    folder.rename(final); folder=final
    xml=ET.parse(folder/'text.html'); pages=[]; findings=list(b['diagnostics'])
    if b.get('latest_only'):
        (folder/'text.html').unlink()
    nodes=[n for n in xml.iter() if n.tag.endswith('}page') or n.tag=='page']
    images=sorted((p for p in folder.iterdir() if p.name.startswith('page-') and p.suffix=='.png'),key=lambda p:int(p.stem.split('-')[-1]))
    if len(images)!=len(nodes): raise Fault('FILE_CORRUPT','Rendered and extracted page counts differ')
    margin=t['policy']['margins']; bp=lambda v:v['value']*({'mm':72/25.4,'pt':72/72.27,'bp':1}[v['unit']])
    for i,(node,image) in enumerate(zip(nodes,images),1):
        width,height=float(node.attrib['width']),float(node.attrib['height']); top,bottom=bp(margin['top']),height-bp(margin['bottom'])
        words=[n for n in node.iter() if n.tag.endswith('}word') or n.tag=='word']; pf=[]
        bounds=[(float(w.attrib['yMin']),float(w.attrib['yMax'])) for w in words if float(w.attrib['yMax'])>=top and float(w.attrib['yMin'])<=bottom]
        # Poppler bbox may omit CJK glyphs despite correct raster output. Measure
        # normal body ink from rendered pixels instead; still require visual review.
        try:
            from PIL import Image
        except ImportError: raise Fault('RUNTIME_UNAVAILABLE','Pillow required for full-script coverage measurement')
        with Image.open(image) as img:
            scale=img.height/height
            gray=img.convert('L')
            crop=gray.crop((round(bp(margin['left'])*scale),round(top*scale),round((width-bp(margin['right']))*scale),round(bottom*scale)))
            mask=crop.point(lambda value: 255 if value<180 else 0)
            rows=[y for y in range(mask.height) if mask.crop((0,y,mask.width,y+1)).getbbox()]
        ratio=(max(rows)+1)/mask.height if rows else 0
        gaps=[(v-u)/scale for u,v in zip(rows,rows[1:])]
        large=any(v>65 for v in gaps)
        if i<len(nodes) and ratio<.8:
            pf.append(finding('LARGE_TRAILING_GAP','Large empty body area before page break; inspect long unbreakable blocks',page=i))
        if large: pf.append(finding('LARGE_GAP','Inspect abnormal internal whitespace; coverage is uncertain',page=i))
        if any(float(w.attrib['xMin'])<bp(margin['left'])-2 or float(w.attrib['xMax'])>width-bp(margin['right'])+2 or float(w.attrib['yMax'])>bottom+2 for w in words):
            pf.append(finding('BODY_OVERFLOW','Text exceeds body bounds',page=i))
        if i==2:
            decision=page_decision(len(nodes),ratio,large or abs(ratio-2/3)*(bottom-top)<=2 or bool(t['policy']['columns']))
            if decision: pf.append(finding(decision,'Second page must clearly exceed 2/3 of usable body height',page=i))
        findings.extend(pf)
        pages.append(dict(page=i,width_bp=width,height_bp=height,render=file_ref(ws,image.relative_to(ws.paths.root).as_posix()),body_regions=[],coverage_estimate=ratio,findings=pf,limitations=['Raster body extent includes Chinese; internal gaps and semantic content need manual review']))
    if len(nodes)>2: findings.append(finding('TOO_MANY_PAGES','At most two pages permitted'))
    result=dict(inspection_id=new_id('inspection'),build_id=b['build_id'],pdf_hash=d['expected_pdf_hash'],page_count=len(pages),pages=pages,findings=findings,limitations=['No automatic semantic or orphan-title proof','Unverified multiple columns cannot pass automatically','Coverage uses normal body top and excludes margins; large internal gaps block'])
    valid_pdf(db,ws,b['build_id'],d['expected_pdf_hash'])
    db.execute('INSERT INTO resume_inspections VALUES(?,?,?,?)',(result['inspection_id'],b['build_id'],dump(result),now()))
    return result


def assessment(db,ws,r,b):
    source=check_source(db,ws,r); blockers=list(source['findings']); reviews={}
    checked=db.execute('SELECT payload_json FROM resume_checks WHERE resume_id=? AND revision=? ORDER BY rowid DESC',(r['resume_id'],r['revision'])).fetchone()
    if not checked:
        blockers.append(finding('SOURCE_CHECK_REQUIRED','Run resume check for this source revision before adoption'))
    else:
        saved=load(checked[0])
        if saved['source_hash']!=r['manifest']['hash'] or saved['policy_revision']!=source['policy_revision']:
            blockers.append(finding('SOURCE_CHECK_STALE','Recorded source check does not match this source and policy'))
        else: blockers.extend(saved['findings'])
    for row in db.execute('SELECT payload_json FROM resume_reviews WHERE build_id=? ORDER BY rowid',(b['build_id'],)):
        v=load(row[0]); reviews[v['scope']]=v
    inspection=db.execute('SELECT payload_json FROM resume_inspections WHERE build_id=? ORDER BY rowid DESC',(b['build_id'],)).fetchone()
    if inspection: blockers+=load(inspection[0])['findings']
    else: return 'pending',source['placeholders'],blockers
    for v in reviews.values(): blockers+=v['findings']
    content = reviews.get('content')
    if content and content['status'] == 'passed':
        from .resume_quality import review_complete
        if not review_complete(frozen(ws, r['manifest']), content.get('line_reviews', [])):
            blockers.append(finding('LINE_REVIEW_REQUIRED', 'Review each current bullet anchor before content can pass'))
    if any(f['blocking'] for f in blockers): return 'needs_fix',source['placeholders'],blockers
    if set(reviews)!= {'content','layout'} or any(v['status']!='passed' for v in reviews.values()): return 'pending',source['placeholders'],blockers
    return 'ready',source['placeholders'],blockers


def status(db,ws,r):
    row=db.execute('SELECT build_id FROM resume_current WHERE resume_id=?',(r['resume_id'],)).fetchone()
    b=get_build(db,row[0]) if row else None; state='pending'; ph=[]; pdf=b['published_pdf'] if b else None
    if b:
        try:
            valid_pdf(db,ws,b['build_id'],pdf['sha256'])
            stale=b['revision']!=r['revision'] or current(ws,r)[0]['hash']!=r['manifest']['hash']
            state,ph,_=assessment(db,ws,r,b) if not stale else ('stale',[],[])
        except Fault: state='stale'
    if not ws.status()['ready']: state='stale'
    # Upstream facts changing never mutate this source; prevent a ready claim.
    upstream=gen.view_generation(db,r['generation_id'])
    if upstream['freshness'] or upstream['status']=='cancelled': state='stale'
    from .modifications import fact_sync
    return dict(revision=r['revision'],source_hash=r['manifest']['hash'],current_build_id=b['build_id'] if b else None,current_pdf=pdf,preview_status=state,delivery_readiness=('needs_fill' if ph else 'ready') if state=='ready' else 'blocked',generation_id=r['generation_id'],pending_fact_sync=fact_sync(db,r,state=='ready'))


def review(db,ws,d):
    r=read(db,d['resume_id']); v=d['review']
    if r['revision']!=d['expected_revision'] or current(ws,r)[0]['hash']!=r['manifest']['hash']: raise Fault('SOURCE_CHANGED','Review source changed')
    b=valid_pdf(db,ws,v['build_id'],v['pdf_hash'])
    if b.get('trial'): raise Fault('REVIEW_INCOMPLETE','Trial is not adopted source; apply selected edits and rebuild')
    if b['resume_id']!=r['resume_id'] or b['revision']!=r['revision'] or v['source_hash']!=r['manifest']['hash']: raise Fault('REFERENCE_MISMATCH','Review source/build differs')
    inspection=db.execute('SELECT payload_json FROM resume_inspections WHERE build_id=? ORDER BY rowid DESC',(b['build_id'],)).fetchone()
    if not inspection: raise Fault('REVIEW_INCOMPLETE','Render/inspect pages before review')
    info=load(inspection[0]); required=set(range(1,info['page_count']+1))
    if v['status']=='passed':
        if any(f['blocking'] for f in v['findings']+info['findings']+check_source(db,ws,r)['findings']): raise Fault('REVIEW_INCOMPLETE','Unresolved blocking findings cannot be passed')
        if set(v['pages_seen'])!=required or len(v['pages_seen'])!=len(required): raise Fault('REVIEW_INCOMPLETE','Review every page exactly once')
        conclusions=v.get('page_results',[])
        if {p['page'] for p in conclusions}!=required or len(conclusions)!=len(required) or any(p['status']!='passed' for p in conclusions): raise Fault('REVIEW_INCOMPLETE','Record each page conclusion')
        if v['scope'] == 'content':
            from .resume_quality import review_complete
            if not review_complete(frozen(ws, r['manifest']), v.get('line_reviews', [])):
                raise Fault('REVIEW_INCOMPLETE', 'Content review must cover each current bullet anchor exactly once')
    if v['resolutions']: raise Fault('REVIEW_INCOMPLETE','Fix and rebuild blocking findings; override adjudication is not implemented')
    rid=new_id('review'); db.execute('INSERT INTO resume_reviews VALUES(?,?,?,?)',(rid,b['build_id'],dump(v),now()))
    state,ph,blockers=assessment(db,ws,r,b)
    return dict(review_id=rid,build_id=b['build_id'],preview_status=state,pending_placeholders=ph,blockers=blockers)
