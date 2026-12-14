"""Confirmed version storage, deterministic current projections and reads."""
from datetime import date

from .ingestion_common import dump, load, evidence
from .protocol import Fault, fingerprint, validate
from .store import cas_head, now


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
