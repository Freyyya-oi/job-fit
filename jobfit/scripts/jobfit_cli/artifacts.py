"""Deterministic artifact reference checks; semantic support stays with the host."""
from . import generation as gen, wiki
from .ingestion_common import dump, source_ref
from .protocol import Fault, validate
from .store import now
from .workspace import new_id


def require(condition, message):
    if not condition: raise Fault('REFERENCE_MISMATCH',message)


def unique(items,key):
    values=[i[key] for i in items]
    require(len(set(values))==len(values),'Duplicate local identifier')
    return set(values)


def identity(db,a):
    blocks={b['block_id']:b['text'] for b in a['jd_blocks']}
    for f in a['identity'].values():
        for r in f['source_refs']: source_ref(db,r)
        for r in f.get('jd_refs',[]):
            require(r['jd_hash']==a['jd_hash'] and r['block_id'] in blocks and r['quote'] in blocks[r['block_id']], 'JD identity locator differs')
        if f['value'] is None:
            require(f['basis']=='unknown','Null identity must be unknown')
            continue
        if f['basis']=='jd': require(bool(f.get('jd_refs')),'JD identity needs block and hash')
        if f['basis']=='user': require(bool(f['source_refs']),'User identity needs original statement')


def evidence_ref(db,snap,r):
    if r['kind']=='experience':
        require(dict(experience_id=r['experience_id'],revision=r['revision']) in snap['experience_versions'],'Experience revision not in snapshot')
        e=wiki.experience(db,r['experience_id'],r['revision'])
        if 'fact_id' in r:
            require(any(f['fact_id']==r['fact_id'] and f['status']=='active' for f in e['body']['facts']),'Fact absent or deleted in snapshot')
        else:
            fields={**{'metadata/'+k:v for k,v in e['metadata'].items()},
                    **{'body/details/'+k:v for k,v in e['body'].get('details', {}).items()},
                    'body/background':e['body']['background'],'body/limitations':e['body']['limitations']}
            require(r['field_path'] in fields and fields[r['field_path']] not in (None,[],''),'Experience field absent')
    else:
        require(r['profile_revision']==snap['profile_revision'],'Profile revision not in snapshot')
        items=wiki.profile(db,r['profile_revision'])[1]
        item=next((i for i in items if i['item_id']==r['item_id'] and i['status']=='active'),None)
        require(item is not None and r['field_path'] in item['fields'] and item['fields'][r['field_path']] not in (None,[],''),'Profile field absent')


def save(db,ws,d):
    kind=d['type']
    a=gen.application(db,d['application']); gen.entry(db,ws,a)
    p=d['payload']; gid=d.get('generation_id')
    g = gen.generation(db, gid, active=True)
    require(g['application'] == d['application'], 'Generation/application version differs')
    require(kind == 'modification_plan', 'Only resume modification plans can be saved')
    from .modifications import plan
    plan(db, ws, g, p)
    aid=d.get('artifact_id') or new_id('artifact')
    if 'artifact_id' in d:
        old=gen.artifact(db,dict(id=aid))
        require(old['type']==kind and old['application']==d['application'] and old['generation_id']==gid,'Artifact ownership/type is immutable')
        if old['revision']!=d['expected_revision']: raise Fault('VERSION_CONFLICT','Artifact head changed')
    result=dict(artifact_id=aid,revision=d['expected_revision']+1,application=d['application'],generation_id=gid,type=kind,payload=p)
    validate(result,'Artifact')
    db.execute('INSERT INTO artifact_versions VALUES(?,?,?,?,?,?,?,?)',(aid,result['revision'],d['application']['id'],d['application']['revision'],gid,kind,dump(result),now()))
    db.execute('INSERT INTO artifact_heads VALUES(?,?) ON CONFLICT(artifact_id) DO UPDATE SET revision=excluded.revision',(aid,result['revision']))
    return result
