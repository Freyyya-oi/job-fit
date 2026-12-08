"""Versioned applications and immutable generation inputs. No model/provider calls."""
from contextlib import closing, nullcontext
from copy import deepcopy

from . import templates, wiki
from .ingestion_common import dump, load, norm, page, evidence, sequence
from .protocol import Fault, digest, success, validate, SCHEMA
from .store import now, receipt, replay, transaction
from .workspace import new_id

SUPPORTED = {p+' '+v for p, verbs in {'application':['create','read','list','revise','status'],
    'generation':['start','read','cancel'], 'artifact':['save','read'], 'template':['inspect','register','list','read']}.items() for v in verbs}


def version(db, table, key, oid, revision=None):
    if revision is None:
        r = db.execute(f'SELECT revision FROM {table}_heads WHERE {key}=?',(oid,)).fetchone()
        if not r:
            raise Fault('RESOURCE_NOT_FOUND', 'Object not found')
        revision = r[0]
    r = db.execute(f'SELECT payload_json FROM {table}_versions WHERE {key}=? AND revision=?',(oid,revision)).fetchone()
    if not r:
        raise Fault('VERSION_NOT_FOUND', 'Object version not found')
    return load(r[0])


def known_fields(record, definition):
    """Project an immutable stored version onto the current wire contract."""
    fields = SCHEMA['$defs'][definition]['properties']
    return {key: value for key, value in record.items() if key in fields}


def application(db, ref):
    stored = version(db,'application','application_id',ref['id'],ref.get('revision'))
    current = known_fields(stored, 'Application')
    for key, field in current['identity'].items():
        shape = SCHEMA['$defs']['Identity']['properties'][key]['properties']
        if field['basis'] not in shape['basis']['enum']:
            current['identity'][key] = dict(value=None, basis='unknown', source_refs=[])
            current['identity_status'] = 'needs_identity'
        else:
            current['identity'][key] = {k: v for k, v in field.items() if k in shape}
    return current


def artifact(db, ref, kind=None):
    a = version(db,'artifact','artifact_id',ref['id'],ref.get('revision'))
    if kind and a['type'] != kind:
        raise Fault('REFERENCE_MISMATCH', 'Artifact type differs')
    if a['type'] not in ('recommendation', 'modification_plan'):
        if kind is None:
            return a  # Historical reads only; the write schema rejects retired kinds.
        raise Fault('REFERENCE_MISMATCH', 'Artifact type differs')
    if a['type'] == 'recommendation':
        for item in a['payload']['items']:
            if 'requirement_id' in item:
                item['legacy_requirement_id'] = item.pop('requirement_id')
    return a


def snapshot(db, sid, *, loaded_experiences=None):
    if db.execute('PRAGMA user_version').fetchone()[0] < 3:
        raise Fault('SCHEMA_INCOMPATIBLE', 'Snapshot requires explicit schema 3 upgrade')
    r = db.execute('SELECT * FROM snapshots WHERE snapshot_id=?',(sid,)).fetchone()
    if not r:
        raise Fault('SNAPSHOT_NOT_FOUND', 'Snapshot does not exist; never fall back to current')
    if 'fact_boundary' in r.keys() and r['fact_boundary'] is not None:
        rows = db.execute("""
            SELECT experience_id, revision FROM (
                SELECT e.experience_id, e.revision, e.status,
                       row_number() OVER (PARTITION BY e.experience_id ORDER BY e.revision DESC) AS ordinal
                FROM experience_versions e JOIN mutations m USING(mutation_id)
                WHERE m.change_sequence <= ?
            ) WHERE ordinal = 1 AND status = 'active'
        """, (r['fact_boundary'],))
        versions = dict(rows)
        versions.update(load(r['overrides_json']))
        exps = [dict(experience_id=k, revision=v) for k,v in sorted(versions.items()) if v is not None]
    else:
        exps = [dict(experience_id=e[0],revision=e[1]) for e in db.execute('SELECT experience_id,revision FROM snapshot_experiences WHERE snapshot_id=? ORDER BY experience_id',(sid,))]
    if loaded_experiences is not None:
        loaded_experiences.extend(wiki.experience(db,e['experience_id'],e['revision']) for e in exps)
    if r['profile_revision']:
        wiki.profile(db,r['profile_revision'])
    return dict(snapshot_id=sid,application_id=r['application_id'],profile_revision=r['profile_revision'],experience_versions=exps,captured_change_sequence=r['captured_change_sequence'])


def generation(db, gid, active=False):
    r = db.execute('SELECT payload_json FROM generations WHERE generation_id=?',(gid,)).fetchone()
    if not r:
        raise Fault('RESOURCE_NOT_FOUND', 'Generation not found')
    g = known_fields(load(r[0]), "Generation")
    if db.execute('SELECT 1 FROM generation_cancellations WHERE generation_id=?',(gid,)).fetchone():
        g['status'] = 'cancelled'
        if active:
            raise Fault('CHANGE_CONFLICT', 'Generation cancelled; saved history remains readable')
    return g


def entry(db, ws, a):
    if not a['template_binding']:
        raise Fault('NEEDS_TEMPLATE', 'Bind a registered template version before analysis or snapshot')
    b = a['template_binding']
    t = templates.read(db,ws,b['template']['id'],b['template']['revision'])
    if t['policy_revision'] != b['policy_revision']:
        raise Fault('REFERENCE_MISMATCH', 'Policy revision differs')
    if a['identity_status'] != 'ready':
        raise Fault('IDENTITY_REQUIRED', 'Clarify company, product and product line together')


def compatible(a,b):
    return all(a[k] == b[k] for k in ('jd_text','identity','template_binding'))


def save_application(db, ws, d, revise=False):
    if revise:
        a = application(db,dict(id=d['application_id']))
        if a['revision'] != d['expected_revision']:
            raise Fault('VERSION_CONFLICT','Application changed')
        a.update(deepcopy(d['patch']))
        a['revision'] += 1
    else:
        a = {**dict(application_id=new_id('app'),revision=1,template_binding=None),**deepcopy(d)}
        if a['template_binding'] is None:
            row = db.execute('SELECT template_id,revision FROM template_heads WHERE is_default=1').fetchone()
            if row:
                t = templates.read(db,ws,row[0],row[1])
                a['template_binding'] = dict(template=dict(id=row[0],revision=row[1]),policy_revision=t['policy_revision'])
    if a['template_binding']:
        b = a['template_binding']; t = templates.read(db,ws,b['template']['id'],b['template']['revision'])
        if b['policy_revision'] != t['policy_revision']:
            raise Fault('REFERENCE_MISMATCH','Template policy differs')
    a['jd_hash'] = digest(a['jd_text'].encode())
    a['jd_blocks'] = [dict(block_id='jd'+str(i+1),text=line) for i,line in enumerate(a['jd_text'].splitlines())]
    from .artifacts import identity
    identity(db,a)
    a.update(identity_status='ready' if all(v['value'] and v['basis'] != 'unknown' for v in a['identity'].values()) else 'needs_identity',
        template_status='bound' if a['template_binding'] else 'needs_template',latest_generation_id=None)
    evidence(db,a['task_requirements'])
    validate(a,'Application')
    db.execute('INSERT INTO application_versions VALUES(?,?,?,?)',(a['application_id'],a['revision'],dump(a),now()))
    db.execute('INSERT INTO application_heads VALUES(?,?) ON CONFLICT(application_id) DO UPDATE SET revision=excluded.revision',(a['application_id'],a['revision']))
    return a


def start(db, ws, d):
    a = application(db,d['application']); entry(db,ws,a)
    if a['template_binding'] != dict(template=d['template'],policy_revision=d['policy_revision']):
        raise Fault('REFERENCE_MISMATCH','Generation template differs from application binding')
    if db.execute('PRAGMA user_version').fetchone()[0] < 6:
        raise Fault('SCHEMA_INCOMPATIBLE', 'Back up the workspace and upgrade to schema 6 before starting generation')
    parent = d.get('parent_generation_id')
    if parent and generation(db,parent)['application']['id'] != d['application']['id']:
        raise Fault('REFERENCE_MISMATCH','Parent generation belongs to another application')
    evidence(db,d.get('task_requirements',a['task_requirements'])); evidence(db,d.get('preferences_snapshot',[]))
    s = d['snapshot']
    boundary = sequence(db)
    overrides = {}
    prof = wiki.profile(db)[0] or None
    if s['mode'] != 'capture_current':
        snap = snapshot(db, s['snapshot_id'])
        if snap['application_id'] != a['application_id']:
            raise Fault('SNAPSHOT_MISMATCH', 'Snapshot belongs to another application')
        base = db.execute('SELECT * FROM snapshots WHERE snapshot_id=?', (s['snapshot_id'],)).fetchone()
        old_app = application(db, dict(id=a['application_id'], revision=base['application_revision']))
        if not compatible(a, old_app):
            raise Fault('REFERENCE_MISMATCH', 'Capture current facts for a changed job or template')
        prof = snap['profile_revision']
        boundary = base['fact_boundary']
        overrides = load(base['overrides_json']) if boundary is not None else {}
        if s['mode'] == 'replace_refs':
            replacements = s['replacements']
            if len({e['experience_id'] for e in replacements}) != len(replacements):
                raise Fault('INVALID_INPUT', 'Duplicate snapshot replacement')
            for ref in replacements:
                exp = wiki.experience(db, ref['experience_id'], ref['revision'])
                overrides[ref['experience_id']] = ref['revision'] if exp['status'] == 'active' else None
            if 'replacement_profile_revision' in s:
                prof = wiki.profile(db, s['replacement_profile_revision'])[0]
    sid = s['snapshot_id'] if s['mode'] == 'reuse' else new_id('snap')
    if s['mode'] != 'reuse':
        db.execute('INSERT INTO snapshots(snapshot_id,application_id,application_revision,profile_revision,created_at,captured_change_sequence,fact_boundary,overrides_json) VALUES(?,?,?,?,?,?,?,?)', (sid,a['application_id'],a['revision'],prof,now(),sequence(db),boundary,dump(overrides)))
        if boundary is None:  # Adopt a pinned snapshot created before schema 6.
            pinned = {e['experience_id']: e['revision'] for e in snap['experience_versions']}
            pinned.update(overrides)
            db.executemany('INSERT INTO snapshot_experiences VALUES(?,?,?)', [(sid,k,v) for k,v in pinned.items() if v is not None])
    g = dict(generation_id=new_id('gen'), application=d['application'], template=d['template'], policy_revision=d['policy_revision'], snapshot_id=sid, profile_revision=prof, task_requirements=d.get('task_requirements', a['task_requirements']), preferences_snapshot=d.get('preferences_snapshot',[]), parent_generation_id=parent, status='active')
    validate(g,'Generation')
    db.execute('INSERT INTO generations VALUES(?,?,?,?,?,?,?,?)',(g['generation_id'],a['application_id'],a['revision'],sid,d['template']['id'],d['template']['revision'],dump(g),now()))
    return g


def view_generation(db,gid):
    g = generation(db,gid)
    g['freshness'] = []
    for e in snapshot(db,g['snapshot_id'])['experience_versions']:
        current=wiki.experience(db,e['experience_id'])['revision']
        if current!=e['revision']: g['freshness'].append(dict(kind='experience',id=e['experience_id'],captured_revision=e['revision'],current_revision=current))
    current=wiki.profile(db)[0] or None
    if current!=g['profile_revision']: g['freshness'].append(dict(kind='profile',id='personal',captured_revision=g['profile_revision'],current_revision=current))
    return g


def status(db,a,ws=None):
    rows=db.execute('SELECT generation_id FROM generations WHERE application_id=? AND application_revision=? ORDER BY rowid DESC',(a['application_id'],a['revision'])).fetchall()
    candidates=[view_generation(db,row[0]) for row in rows]
    g=next((candidate for candidate in candidates if candidate['status']!='cancelled'),candidates[0] if candidates else None)
    state='generation_pending'
    if g: state='cancelled' if g['status']=='cancelled' else 'source_pending'
    if a['identity_status']!='ready': state='needs_identity'
    if not a['template_binding']: state='needs_template'
    from .resumes import finding
    build_id=None; blockers=[]
    if ws and g and g['status']!='cancelled' and db.execute('PRAGMA user_version').fetchone()[0]>=4:
        row=db.execute('SELECT resume_id FROM resume_heads WHERE application_id=?',(a['application_id'],)).fetchone()
        if row:
            from . import resumes, builds
            source=resumes.read(db,row[0])
            if source['generation_id']==g['generation_id']:
                preview=builds.status(db,ws,source)
                build_id=preview['current_build_id']
                state='ready' if preview['preview_status']=='ready' else 'review_pending'
                b=builds.get_build(db,build_id) if build_id else None
                blockers=builds.assessment(db,ws,source,b)[2] if b else [finding('BUILD_REQUIRED','Build the current source before review')]
                if preview['preview_status']=='stale': blockers.append(finding('SOURCE_STALE','Source, generation or published PDF is stale'))
    if state!='ready' and not blockers:
        blockers.append(finding(state.upper(),{'needs_identity':'Complete required job identity','needs_template':'Bind a template','generation_pending':'Start generation','source_pending':'Create or adopt the current source','review_pending':'Complete same-version source check, build, inspection and both reviews','cancelled':'All generations for this application revision are cancelled'}[state]))
    return dict(generation_id=g['generation_id'] if g else None,status=state,build_id=build_id,blockers=blockers)


def dispatch(ws,req):
    if ws.identity(req['workspace_id'])['schema_version']<3:
        raise Fault('SCHEMA_INCOMPATIBLE','Stage 3 requires explicit schema 3 upgrade')
    c,d=req['command'],req['data']
    if c=='template register': return templates.Templates(ws).create(req)
    read_only=c in ('template read','template list','application read','application list','application status','generation read','artifact read')
    with (nullcontext() if read_only else ws.gate()), closing(ws.db(readonly=read_only)) as db, transaction(db, write=not read_only):
        if req.get('request_id'):
            old=replay(db,req)
            if old: return old
        if c=='template inspect':
            result=templates.inspect(ws,d)
            db.execute('INSERT INTO template_inspections VALUES(?,?,?)',(result['inspection_id'],dump(result),now()))
        elif c=='template read': result=templates.read(db,ws,d['template_id'],d.get('revision'))
        elif c=='template list':
            result=dict(items=[])
            for r in db.execute('SELECT h.*,v.display_name FROM template_heads h JOIN template_versions v ON v.template_id=h.template_id AND v.revision=h.revision ORDER BY h.template_id'):
                t=templates.read(db,ws,r['template_id'],r['revision'])
                result['items'].append(dict(template_id=r['template_id'],revision=r['revision'],display_name=r['display_name'],is_default=bool(r['is_default']),main_file=t['main_file']))
        elif c in ('application create','application revise'): result=save_application(db,ws,d,c.endswith('revise'))
        elif c in ('application read','application status'):
            result=application(db,dict(id=d['application_id'],**({'revision':d['revision']} if 'revision' in d else {})))
            state=status(db,result,ws)
            if c.endswith('status'): result=state
            else: result['latest_generation_id']=state['generation_id']
        elif c=='application list':
            items=[]
            for r in db.execute('SELECT application_id FROM application_heads ORDER BY application_id'):
                a=application(db,dict(id=r[0]))
                if not d.get('query') or norm(d['query']) in norm(a['jd_text']+dump(a['identity'])):
                    items.append({k:a[k] for k in ('application_id','revision','identity_status','template_status')})
            result=page(items,d,sequence(db))
        elif c=='generation start': result=start(db,ws,d)
        elif c=='generation read': result=view_generation(db,d['generation_id'])
        elif c=='generation cancel':
            generation(db,d['generation_id'])
            db.execute('INSERT OR IGNORE INTO generation_cancellations VALUES(?,?,?)',(d['generation_id'],d['reason'],now()))
            result=dict(generation_id=d['generation_id'],status='cancelled',saved_refs=[dict(id=r[0],revision=r[1]) for r in db.execute('SELECT artifact_id,revision FROM artifact_versions WHERE generation_id=? ORDER BY rowid',(d['generation_id'],))])
        elif c=='artifact read': result=artifact(db,dict(id=d['artifact_id'],**({'revision':d['revision']} if 'revision' in d else {})))
        else:
            from .artifacts import save
            result=save(db,ws,d)
        response=success(req,result); validate(response,c.replace(' ','_')+'_response')
        if c.endswith((' create',' revise',' start',' cancel',' save',' inspect')):
            db.execute('UPDATE workspace_meta SET change_sequence=change_sequence+1')
            receipt(db,req,response)
        ws.hook('business_transaction')
    ws.hook('business_commit')
    return response
