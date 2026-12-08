"""Confirmed version storage, deterministic current projections and reads."""
from datetime import date

from .ingestion_common import dump, load, page, evidence, sequence
from .protocol import Fault, fingerprint, validate
from .store import cas_head, now
from .workspace import new_id


QUERY_ENGINE_VERSION = '2'


def dates(fields):
    intervals = {}
    for key in ('start_date', 'end_date'):
        value = fields.get(key)
        if value:
            try:
                parts = [int(p) for p in value.split('-')]
                lo = date(* (parts + [1] * (3 - len(parts))))
                if len(parts) == 3:
                    hi = lo
                elif len(parts) == 1:
                    hi = date(parts[0], 12, 31)
                else:
                    import calendar
                    hi = date(parts[0], parts[1], calendar.monthrange(*parts)[1])
                intervals[key] = lo, hi
            except ValueError:
                raise Fault('INVALID_INPUT', 'Invalid calendar date')
    if len(intervals) == 2 and intervals['start_date'][0] > intervals['end_date'][1]:
        raise Fault('INVALID_INPUT', 'Start date is later than end date')


def covered(db, fields, links):
    if set(links) - set(fields):
        raise Fault('REFERENCE_MISMATCH', 'Evidence references an unknown field')
    for key, value in fields.items():
        if value is not None and value != [] and not any(e['relation'] == 'supports' for e in links.get(key, [])):
            raise Fault('REFERENCE_MISMATCH', 'Nonempty field requires supporting evidence')
    evidence(db, links)


def experience(db, eid, revision=None):
    if revision is None:
        h = db.execute('SELECT revision FROM experience_heads WHERE experience_id=?', (eid,)).fetchone()
        if not h:
            raise Fault('RESOURCE_NOT_FOUND', 'Experience not found')
        revision = h[0]
    row = db.execute('SELECT * FROM experience_versions WHERE experience_id=? AND revision=?', (eid, revision)).fetchone()
    if not row:
        raise Fault('VERSION_NOT_FOUND', 'Experience version not found')
    m = {k: row[k] for k in ('type', 'title', 'organization', 'role', 'start_date', 'end_date', 'is_current')}
    if m['is_current'] is not None:
        m['is_current'] = bool(m['is_current'])
    body = load(row['body_json'])
    for fact in body['facts']:
        fact.pop('derived_terms', None)  # Ignore retired metadata in historical versions.
    return dict(experience_id=eid, revision=revision, status=row['status'], metadata=m, body=body)


def profile(db, revision=None):
    if revision is None:
        row = db.execute("SELECT revision FROM profile_head WHERE profile_id='personal'").fetchone()
        if not row:
            return 0, []
        revision = row[0]
    row = db.execute("SELECT items_json FROM profile_versions WHERE profile_id='personal' AND revision=?", (revision,)).fetchone()
    if not row:
        raise Fault('VERSION_NOT_FOUND', 'Profile version not found')
    return revision, load(row[0])


def fact_context(exp, fact):
    result = dict(experience_id=exp['experience_id'], revision=exp['revision'], fact=fact,
        metadata=exp['metadata'], background=exp['body']['background'], field_evidence=exp['body']['field_evidence'], experience_limitations=exp['body']['limitations'])
    if 'details' in exp['body']:
        result['details'] = exp['body']['details']
    return result


def overview(exp):
    return {**{k: exp[k] for k in ('experience_id', 'revision', 'status', 'metadata')},
            'summary': exp['body']['background'] or '', 'limitations': exp['body']['limitations'],
            **({'details': exp['body']['details']} if 'details' in exp['body'] else {})}


def rebuild(db, exp):
    eid = exp['experience_id']
    db.execute('DELETE FROM overview_index WHERE experience_id=?', (eid,))
    db.execute('DELETE FROM contextual_fact_index WHERE experience_id=?', (eid,))
    if exp['status'] == 'archived':
        return
    db.execute('INSERT INTO overview_index VALUES(?,?,?,1)', (eid, exp['revision'], dump(overview(exp))))
    for f in exp['body']['facts']:
        if f['status'] == 'active':
            db.execute('INSERT INTO contextual_fact_index VALUES(?,?,?,?,?,2)',
                (eid, f['fact_id'], exp['revision'], '', f['text']))


def links(db, table, oid, revision, groups):
    for n, (path, e) in enumerate(groups):
        db.execute(f'INSERT INTO {table} VALUES(?,?,?,?,?,?,?,?)', (oid, revision, n, path, e['source_id'], e['parse_revision'], e['block_id'], dump(e)))


def save_experience(db, exp, expected, mutation):
    exp['revision'] = expected + 1
    validate(exp, 'Experience')
    dates(exp['metadata'])
    fields = {**exp['metadata'], **{'details/'+k:v for k,v in exp['body'].get('details', {}).items()},
              'background': exp['body']['background'], 'limitations': exp['body']['limitations']}
    covered(db, fields, exp['body']['field_evidence'])
    evidence(db, exp)
    eid, m = exp['experience_id'], exp['metadata']
    if expected == 0:
        db.execute('INSERT INTO experiences VALUES(?,?)', (eid, now()))
    db.execute('INSERT INTO experience_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (eid, exp['revision'], mutation, exp['status'], m['type'], m['title'], m['organization'], m['role'], m['start_date'], m['end_date'], m['is_current'], dump(exp['body']), 1, fingerprint(exp), now()))
    cas_head(db, 'experience_heads', 'experience_id', eid, expected, exp['revision'])
    rebuild(db, exp)
    groups = [(k, e) for k, es in exp['body']['field_evidence'].items() for e in es]
    groups += [('facts/' + f['fact_id'], e) for f in exp['body']['facts'] for e in f['evidence']]
    links(db, 'evidence_links', eid, exp['revision'], groups)


def save_profile(db, items, expected, mutation):
    if sum(i['section'] == 'basic' and i['status'] == 'active' for i in items) > 1:
        raise Fault('CHANGE_CONFLICT', 'Only one active basic profile item is allowed')
    for item in items:
        validate(item, 'ProfileItem')
        dates(item['fields'])
        covered(db, item['fields'], item['field_evidence'])
    if (any(i['section']=='basic' and i['status']=='active' and i['fields'].get('awards_status')=='none' for i in items)
            and any(i['section']=='awards' and i['status']=='active' for i in items)):
        raise Fault('CHANGE_CONFLICT', 'Confirmed no-awards conflicts with active award items')
    if not expected:
        db.execute("INSERT INTO profiles VALUES('personal',?)", (now(),))
    db.execute("INSERT INTO profile_versions VALUES('personal',?,?,?,?,?,?)", (expected + 1, mutation, dump(items), 1, fingerprint(items), now()))
    cas_head(db, 'profile_head', 'profile_id', 'personal', expected, expected + 1)
    db.execute('DELETE FROM profile_item_index')
    for item in items:
        if item['status'] == 'active':
            db.execute("INSERT INTO profile_item_index VALUES('personal',?,?,?,?)", (item['item_id'], expected + 1, item['section'], dump(item['fields'])))
    links(db, 'profile_evidence_links', 'personal', expected + 1,
        [(i['item_id'] + '/' + k, e) for i in items for k, es in i['field_evidence'].items() for e in es])


def audit(db, req, result):
    if req['data'].get('context', {}).get('mode') == 'snapshot':
        return result
    rid = new_id('retrieval')
    # Store references, never another mutable copy of fact bodies.
    refs = []
    for item in result.get('items', result.get('facts', [])):
        ref = {k: item[k] for k in ('experience_id', 'revision', 'item_id') if k in item}
        if 'fact' in item:
            ref['fact_id'] = item['fact']['fact_id']
        if 'profile_revision' in result and 'item_id' in item:
            ref.update(profile_revision=result['profile_revision'], field_paths=list(item['fields']))
        refs.append(ref)
    if result.get('scope') == 'full':
        exp = result['experience']
        parent = dict(experience_id=exp['experience_id'], revision=exp['revision'])
        refs.append(parent)
        refs.extend(dict(parent, fact_id=f['fact_id']) for f in exp['body']['facts'])
    if 'experience_id' in result:
        refs.append(dict(experience_id=result['experience_id'], revision=result['revision']))
        refs.extend(dict(experience_id=result['experience_id'], revision=result['revision'], fact_id=f['fact']['fact_id']) for f in result.get('facts', []))
    if 'profile_revision' in result:
        refs.append(dict(profile_revision=result['profile_revision']))
    db.execute('INSERT INTO retrieval_receipts VALUES(?,?,?,?,?,?,?)', (rid, req['request_id'], req['command'], sequence(db), dump(req['data']), dump(refs), now()))
    result['retrieval_id'] = rid
    return result


def read(db, req):
    d, command = req['data'], req['command']
    mode = d.get('context', {}).get('mode', 'current')
    snap = None
    exps = []
    if mode == 'snapshot':
        from .generation import snapshot
        snap = snapshot(db, d['context']['snapshot_id'], loaded_experiences=exps if command in ('wiki overview', 'wiki search') else None)
    revision = d.get('context', {}).get('revision')
    binding = dict(snapshot_id=snap['snapshot_id'],query_engine_version='1') if snap else sequence(db)
    if command == 'wiki search':
        items = [dict(experience_id=exp['experience_id'], revision=exp['revision'], fact=fact,
                      experience_limitations=exp['body']['limitations'])
                 for exp in exps if exp['status'] == 'active'
                 for fact in exp['body']['facts'] if fact['status'] == 'active']
        binding = dict(snapshot_id=snap['snapshot_id'], query_engine_version=QUERY_ENGINE_VERSION)
        return dict(page(items, d, binding, 100), **binding, observed_change_sequence=snap['captured_change_sequence'])
    if command == 'profile read':
        rev, items = (profile(db, snap['profile_revision']) if snap['profile_revision'] else (0, [])) if snap else profile(db, revision)
        if d.get('item_ids'):
            if not set(d['item_ids']) <= {i['item_id'] for i in items}:
                raise Fault('REFERENCE_MISMATCH', 'Profile item missing')
            items = [i for i in items if i['item_id'] in d['item_ids']]
        if d.get('fields'):
            filtered = []
            for item in items:
                allowed = {k for k in item['fields'] if k in d['fields'] or item['section'] + '/' + k in d['fields']}
                if allowed:
                    item['fields'] = {k: v for k, v in item['fields'].items() if k in allowed}
                    item['field_evidence'] = {k: v for k, v in item['field_evidence'].items() if k in allowed}
                    filtered.append(item)
            items = filtered
        return audit(db, req, dict(profile_revision=rev or None, items=items, limitations=[] if rev else ['profile_missing']))
    if command == 'wiki history':
        experience(db, d['experience_id'])
        rows = db.execute('SELECT revision,mutation_id,committed_at,status FROM experience_versions WHERE experience_id=? ORDER BY revision', (d['experience_id'],)).fetchall()
        return page([dict(revision=r['revision'], mutation_id=r['mutation_id'], committed_at=r['committed_at'], summary=r['status']) for r in rows], d, sequence(db))
    if command == 'wiki read':
        if snap:
            revision = next((e['revision'] for e in snap['experience_versions'] if e['experience_id'] == d['experience_id']), None)
            if revision is None:
                raise Fault('SNAPSHOT_MISMATCH', 'Experience is not in snapshot')
        exp = experience(db, d['experience_id'], revision)
        if d['scope'] == 'full':
            return audit(db, req, dict(scope='full', experience=exp))
        facts = exp['body']['facts']
        if d.get('fact_ids'):
            if not set(d['fact_ids']) <= {f['fact_id'] for f in facts}:
                raise Fault('REFERENCE_MISMATCH', 'Fact is not in this experience version')
            facts = [f for f in facts if f['fact_id'] in d['fact_ids']]
        result = dict(experience_id=exp['experience_id'], revision=exp['revision'], scope=d['scope'], metadata=exp['metadata'], background=exp['body']['background'],
            facts=[fact_context(exp, f) for f in facts], limitations=exp['body']['limitations'])
        if 'details' in exp['body']:
            result['details'] = exp['body']['details']
        if d['scope'] == 'experience':
            result['experience'] = exp
        return audit(db, req, result)
    filters = d.get('filters', {})
    if not snap:
        heads = db.execute('SELECT experience_id, revision FROM experience_heads ORDER BY experience_id')
        exps = [experience(db, eid, rev) for eid, rev in heads]
        exps = [e for e in exps if e['status'] == 'active']
    exps = [e for e in exps if (not filters.get('experience_ids') or e['experience_id'] in filters['experience_ids']) and
            (not filters.get('experience_types') or e['metadata']['type'] in filters['experience_types'])]
    return page([overview(e) for e in exps], d, binding)
