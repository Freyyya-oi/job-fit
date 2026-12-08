"""Version-bound plans and receipt-derived fact synchronization; no fact writes."""
from . import generation as gen
from .artifacts import require, evidence_ref, unique
from .ingestion_common import load, source_ref
from .protocol import Fault


def plan(db, ws, g, p):
    from .resumes import read, current
    from .builds import valid_pdf, get_build
    r=read(db,p['resume_id'])
    require(r['generation_id']==g['generation_id'],'Plan generation differs')
    if r['revision']!=p['base_revision'] or r['manifest']['hash']!=p['base_source_hash'] or current(ws,r)[0]['hash']!=p['base_source_hash']:
        raise Fault('PLAN_STALE','Plan base changed')
    b=valid_pdf(db,ws,p['build_id'],p['pdf_hash'])
    require(not b.get('trial') and b['resume_id']==r['resume_id'] and b['revision']==r['revision'],'Plan build differs')
    source_ref(db,p['user_instruction_ref'],user=True)
    ids={a['id'] for a in r['anchors']}
    require(set(p['protected_anchor_ids'])<=ids,'Protected anchor missing')
    unique(p['options'],'option_id')
    require({o['target_pages'] for o in p['options']}=={1,2},'Describe both one and two page alternatives, including unavailable reasons')
    i=db.execute('SELECT payload_json FROM resume_inspections WHERE build_id=? ORDER BY rowid DESC',(b['build_id'],)).fetchone()
    require(i is not None,'Inspect base PDF before planning')
    inspection=load(i[0]); ratio=inspection['pages'][1]['coverage_estimate'] if inspection['page_count']>1 else None
    require(p['observed']['page_count']==inspection['page_count'] and p['observed']['second_page_ratio']==ratio,'Observed layout differs')
    for o in p['options']:
        require(bool(o['limitations']) if o['feasible']=='unavailable' else bool(o['changes']),'Explain unavailable option or concrete changes')
        for c in o['changes']:
            require(c['anchor_id'] in ids,'All changes require explicit existing anchors')
            require(c['anchor_id'] not in p['protected_anchor_ids'],'Cannot change protected addition')
            for e in c['evidence']: evidence_ref(db,gen.snapshot(db,g['snapshot_id']),e)
        if o['validation']=='checked':
            trial=get_build(db,o['verified_build_id'])
            require(trial.get('trial') is not None and trial['trial']['option_id']==o['option_id'] and trial['resume_id']==r['resume_id'] and trial['revision']==r['revision'],'Checked option needs its isolated trial')
            base=gen.artifact(db,trial['trial']['plan'],'modification_plan')['payload']
            old=next(x for x in base['options'] if x['option_id']==o['option_id'])
            require({k:v for k,v in old.items() if k not in ('validation','verified_build_id')}=={k:v for k,v in o.items() if k not in ('validation','verified_build_id')},'Trial option changed')
            require(base['base_source_hash']==p['base_source_hash'] and base['protected_anchor_ids']==p['protected_anchor_ids'],'Trial base or protected scope changed')
            row=db.execute('SELECT payload_json FROM resume_inspections WHERE build_id=? ORDER BY rowid DESC',(trial['build_id'],)).fetchone()
            require(trial['status']=='succeeded' and row is not None,'Trial needs successful build and inspection')
            inspected=load(row[0])
            require(inspected['page_count']==o['target_pages'] and not any(f['blocking'] for f in inspected['findings']),'Trial does not meet option layout')


def selection(db,ws,r,s,edits,trial=False):
    from .resumes import current
    a=gen.artifact(db,s['plan'],'modification_plan'); p=a['payload']
    if p['resume_id']!=r['resume_id'] or p['base_revision']!=r['revision'] or p['base_source_hash']!=r['manifest']['hash'] or current(ws,r)[0]['hash']!=p['base_source_hash']:
        raise Fault('PLAN_STALE','Selected plan base changed')
    o=next((x for x in p['options'] if x['option_id']==s['option_id']),None)
    require(o is not None and o['feasible']=='candidate','Option unavailable')
    if not trial and o['requires_user_choice']:
        require('user_instruction_ref' in s,'Explicit user choice required')
        source_ref(db,s['user_instruction_ref'],user=True)
    allowed={c['anchor_id'] for c in o['changes']}
    require(all(e['op']=='replace_anchor' and e['anchor_id'] in allowed and e['anchor_id'] not in p['protected_anchor_ids'] for e in edits),'Selected edits exceed authorized anchors')
    if not trial and o['validation']=='checked':
        from .builds import get_build
        require(edits==get_build(db,o['verified_build_id'])['trial']['edits'],'Checked trial bytes differ; create a new trial')
    return o


def adopt(db,r,a):
    old=gen.generation(db,r['generation_id']); new=gen.generation(db,a['generation_id'],active=True)
    require(new['application']==old['application'] and new['parent_generation_id']==old['generation_id'] and new['template']==old['template'] and new['policy_revision']==old['policy_revision'],'Adoption parent/application/template differs')
    before={('experience',e['experience_id']):e['revision'] for e in gen.snapshot(db,old['snapshot_id'])['experience_versions']}
    after={('experience',e['experience_id']):e['revision'] for e in gen.snapshot(db,new['snapshot_id'])['experience_versions']}
    before[('profile','personal')]=old['profile_revision'] or 0; after[('profile','personal')]=new['profile_revision'] or 0
    effects={}
    for mid in a['mutation_ids']:
        row=db.execute('SELECT target_kind,effects_json FROM mutations WHERE mutation_id=?',(mid,)).fetchone()
        require(row is not None,'Mutation is not committed')
        for e in load(row[1]): effects.setdefault((row[0],e['id']),[]).append(e)
    changed={k for k in before.keys()|after.keys() if before.get(k,0)!=after.get(k,0)}
    require(changed==set(effects),'Snapshot changes must match committed mutations exactly')
    for k,ee in effects.items():
        rev=before.get(k,0)
        for e in sorted(ee,key=lambda x:x['before']):
            require(e['before']==rev,'Mutation chain does not start at adopted snapshot'); rev=e['after']
        if k not in after and k[0]=='experience':
            from .wiki import experience
            require(experience(db,k[1],rev)['status']=='archived','Removed snapshot reference is not archived')
        else: require(after[k]==rev,'Snapshot does not adopt mutation result')
    return new


def fact_sync(db,r,ready=False):
    # Derive from immutable receipts and original source references, including the
    # crash gap before any source operation exists. Never write or roll back Wiki.
    from .resumes import read
    first=read(db,r['resume_id'],1); start=gen.generation(db,first['generation_id'])
    baseline={('experience',e['experience_id']):e['revision'] for e in gen.snapshot(db,start['snapshot_id'])['experience_versions']}
    baseline[('profile','personal')]=start['profile_revision'] or 0
    adopted=set(r.get('mutation_ids',[])); result=[]
    history=[load(x[0]) for x in db.execute('SELECT payload_json FROM resume_versions WHERE resume_id=? AND revision<=? ORDER BY revision',(r['resume_id'],r['revision']))]
    # A completed historical adoption remains complete when a later source edit
    # awaits review. Both reviews must belong to the same non-trial build.
    completed=set(); scopes={}
    for row in db.execute('SELECT b.revision,b.payload_json,v.payload_json FROM resume_builds b JOIN resume_reviews v USING(build_id) WHERE b.resume_id=? AND b.revision<=? ORDER BY v.rowid',(r['resume_id'],r['revision'])):
        build, review=load(row[1]),load(row[2])
        if build.get('trial') or build['status']!='succeeded': continue
        per_build=scopes.setdefault(build['build_id'],{})
        per_build[review['scope']]=review['status']
        if per_build=={'content':'passed','layout':'passed'}: completed.add(row[0])
    captured=gen.snapshot(db,start['snapshot_id'])['captured_change_sequence']
    for row in db.execute('SELECT mutation_id,target_kind,effects_json FROM mutations WHERE change_sequence>? ORDER BY change_sequence',(captured,)):
        for e in load(row[2]):
            key=(row[1],e['id'])
            if key not in baseline and row[0] not in adopted: continue
            if e['before']<baseline.get(key,0): continue
            anchors=sorted({c['anchor_id'] for v in history for c in v['claims'] for ref in c['evidence'] if (ref['kind'],ref.get('experience_id','personal'))==key})
            adoption=next((v for v in history if row[0] in v.get('mutation_ids',[])),None)
            done=any(v['revision'] in completed and row[0] in v.get('mutation_ids',[]) for v in history)
            state=('complete' if ready or done else 'source_updated_review_pending') if row[0] in adopted else 'facts_committed_resume_pending'
            result.append(dict(mutation_id=row[0],target_kind=row[1],target_id=e['id'],from_revision=e['before'],to_revision=e['after'],status=state,generation_id=adoption['generation_id'] if adoption else None,affected_anchor_ids=anchors))
    return result
