"""Versioned proposals, decisions and atomic shared commit kernel."""
from copy import deepcopy

from . import changes as engine
from . import wiki
from .ingestion_common import dump, load, refs, evidence, source_ref, sequence, norm
from .protocol import Fault, fingerprint, success, validate
from .store import now
from .workspace import new_id


def get(db, did, revision=None):
    row = db.execute('SELECT * FROM drafts WHERE draft_id=?', (did,)).fetchone()
    if not row:
        raise Fault('RESOURCE_NOT_FOUND', 'Draft not found')
    ver = db.execute('SELECT payload_json FROM draft_versions WHERE draft_id=? AND revision=?', (did, revision or row['revision'])).fetchone()
    if not ver:
        raise Fault('VERSION_NOT_FOUND', 'Draft version not found')
    draft = load(ver[0])
    for entry in draft['entries']:
        change = entry['change']
        if change['operation'] in ('add_fact', 'update_fact'):
            change['proposed'].pop('derived_terms', None)
    return draft


def entry(c):
    return dict(change=deepcopy(c), status='pending', edit_origin='model', content_fingerprint=None,
                decision_ids=[], mutation_id=None, before_summary='')


def view(db, draft, historical=False):
    result = {k: draft[k] for k in ('draft_id', 'revision', 'target_kind')}
    entries = deepcopy(draft['entries'])
    stale = False
    if not historical:
        try:
            fps, bs, stale, *_ = engine.projected(db, draft)
        except Fault as exc:
            if exc.code not in ('CHANGE_CONFLICT', 'REFERENCE_MISMATCH', 'DEPENDENCY_NOT_SATISFIED', 'RESOURCE_NOT_FOUND'):
                raise
            fps, bs, stale = {}, {}, True
            for e in entries:
                if e['status'] == 'pending':
                    e['content_fingerprint'] = None
        for e in entries:
            cid = e['change']['change_id']
            if cid in fps:
                e['content_fingerprint'] = fps[cid]
            if cid in bs:
                e['before_summary'] = dump(bs[cid])
    pending = any(e['status'] == 'pending' for e in entries)
    result.update(changes=entries, needs_rebase=stale, status='partially_committed' if pending and any(e['status'] == 'committed' for e in entries) else ('open' if pending else 'closed'))
    return result


def persist(db, draft):
    result = view(db, draft)
    draft['entries'] = result['changes']
    db.execute('INSERT INTO draft_versions VALUES(?,?,?,?)', (draft['draft_id'], draft['revision'], dump(draft), now()))
    db.execute('UPDATE drafts SET revision=? WHERE draft_id=?', (draft['revision'], draft['draft_id']))
    db.execute('DELETE FROM pending_change_targets WHERE draft_id=?', (draft['draft_id'],))
    for e in draft['entries']:
        if e['status'] == 'pending':
            c = e['change']; key = engine.target_key(c, draft['mapping'])
            exp = c.get('expected_profile_revision', c.get('target', {}).get('expected_revision', 0))
            db.execute('INSERT INTO pending_change_targets VALUES(?,?,?,?,?,?)', (draft['draft_id'], draft['revision'], c['change_id'], draft['target_kind'], key, exp))
    return result


def identity_fields(fields, names):
    values = {k: ' '.join(norm(str(fields[k])).split()) for k in names if fields.get(k) is not None}
    if not values:
        values = {k: ' '.join(norm(v).split()) if isinstance(v, str) else v for k,v in fields.items()}
    return fingerprint(values)


def changed_fields(c):
    if c['operation'] == 'update_metadata':
        p = c['proposed']
        return ({'metadata.' + k for k in p.get('metadata', {})} |
                {'details.' + k for k in p.get('details', {})} |
                {k for k in ('background', 'limitations') if k in p})
    return {'fields.' + k for k in c.get('fields', {})}


def decision_keys(c, draft, field=None):
    mapping = draft['mapping']
    key = engine.target_key(c, mapping)
    creators = {e['change'].get('client_ref'): e['change'] for e in draft['entries']}
    if key.startswith('virtual_'):
        parent = c if c['operation'] == 'create_experience' else creators.get(c['target'].get('experience_ref'))
        if not parent or parent['operation'] != 'create_experience':
            raise Fault('DEPENDENCY_NOT_SATISFIED', 'Missing parent experience')
        key = identity_fields(parent['proposed']['metadata'], ('type', 'title', 'organization', 'start_date'))
    item = c.get('item_id')
    if c['operation'] == 'add_item':
        fields = {'education': ('institution', 'degree', 'major', 'start_date'),
                  'basic': ('name', 'email', 'phone'), 'skills': ('category', 'name'),
                  'courses': ('name', 'education_label'),
                  'awards': ('name', 'level', 'date', 'issuer')}.get(c['section'], ())
        item = identity_fields(c['fields'], fields)
    t = c.get('target', {})
    fact = t.get('fact_id') or mapping.get(t.get('fact_ref'))
    if 'fact_ref' in t and not fact:
        creator = creators.get(t['fact_ref'])
        if not creator or creator['operation'] != 'add_fact':
            raise Fault('DEPENDENCY_NOT_SATISFIED', 'Missing proposed fact')
        fact = identity_fields(creator['proposed'], ('text',))
    target = dict(target=key, section=c.get('section'), item=item, fact=fact, operation=c['operation'])
    if c['operation'] in ('update_metadata', 'update_fields'):
        target['fields'] = [field] if field else sorted(changed_fields(c))
    body = {k: v for k, v in c.items() if k not in ('change_id', 'depends_on', 'reason', 'prior_rejection_id', 'new_evidence_refs', 'client_ref', 'expected_profile_revision')}
    if 'target' in body:
        body['target'] = {k: v for k, v in body['target'].items() if k != 'expected_revision'}
        if 'experience_ref' in body['target']:
            body['target'].pop('experience_ref')
            body['target']['experience_id'] = key
        if 'fact_ref' in body['target']:
            body['target'].pop('fact_ref')
            body['target']['fact_id'] = fact
    return fingerprint(target), fingerprint(body)


def rejection_snapshot(db, row, current):
    # The first immutable version containing this decision is the rejection
    # context. Later parent commits/edits must never rewrite its business identity.
    for version in db.execute('SELECT payload_json FROM draft_versions WHERE draft_id=? ORDER BY revision', (row['draft_id'],)):
        saved = load(version[0])
        for e in saved['entries']:
            if row['decision_id'] in e['decision_ids']:
                context = saved.get('decision_contexts', {}).get(row['decision_id'], saved)
                change = next(v['change'] for v in context['entries'] if v['change']['change_id'] == row['change_id'])
                return context, change
    if current['draft_id'] == row['draft_id']:
        for e in current['entries']:
            if row['decision_id'] in e['decision_ids']:
                context = current.get('decision_contexts', {}).get(row['decision_id'], current)
                change = next(v['change'] for v in context['entries'] if v['change']['change_id'] == row['change_id'])
                return deepcopy(context), change
    raise Fault('FILE_CORRUPT', 'Rejection has no immutable draft context')


def rejection_check(db, c, draft):
    target, content = decision_keys(c, draft)
    rows = db.execute("SELECT * FROM decisions WHERE scope!='lift' AND NOT EXISTS (SELECT 1 FROM decisions l WHERE l.supersedes=decisions.decision_id AND l.scope='lift')").fetchall()
    prior = c.get('prior_rejection_id')
    matching = []
    for row in rows:
        prior_draft, prior_change = rejection_snapshot(db, row, draft)
        # Map only reference IDs assigned by a later commit, while retaining the
        # original creator metadata. This also supports existing decision rows.
        latest = get(db, row['draft_id'])
        prior_target, _ = decision_keys(prior_change, prior_draft)
        candidates = {target}
        aliased = deepcopy(prior_draft)
        aliased['mapping'].update(latest['mapping'])
        candidates_prior = {prior_target, decision_keys(prior_change, aliased)[0]}
        # These target formats are unchanged: the persisted key is authoritative
        # even for a legacy batch that edited the parent after rejecting a child.
        # Changed field/item formats instead use the frozen context for scope.
        if prior_change['operation'] not in ('update_metadata', 'update_fields', 'add_item'):
            candidates_prior.add(row['target_key'])
        if c['operation'] in ('update_metadata', 'update_fields') and prior_change['operation'] == c['operation']:
            overlap = changed_fields(c) & changed_fields(prior_change)
            candidates = {decision_keys(c, draft, f)[0] for f in overlap}
            candidates_prior = {decision_keys(prior_change, context, f)[0] for context in (prior_draft, aliased) for f in overlap}
        if not candidates & candidates_prior:
            continue
        # A parent can have many independent facts. A user can explicitly link
        # a later update with different wording to the earlier rejected fact.
        if c['operation'] == 'add_fact' and prior != row['decision_id'] and identity_fields(c['proposed'], ('text',)) != identity_fields(prior_change['proposed'], ('text',)):
            continue
        matching.append(row['decision_id'])
        if row['scope'] == 'persistent':
            raise Fault('CHANGE_CONFLICT', 'Persistent exclusion requires explicit lift')
        if row['content_key'] == content:
            raise Fault('CHANGE_CONFLICT', 'Identical rejected proposal cannot be reintroduced')
        if prior == row['decision_id']:
            def location(r):
                return (r['source_id'], r['parse_revision'], r['block_id'])
            old = {location(load(r)) for r in load(row['evidence_json'])}
            new = {location(r) for r in c.get('new_evidence_refs', [])}
            if not new or new <= old or not c.get('reason'):
                raise Fault('CHANGE_CONFLICT', 'Reproposal needs new evidence and explanation')
            evidence(db, c['new_evidence_refs'])
    if prior and prior not in matching:
        raise Fault('REFERENCE_MISMATCH', 'Prior rejection does not match target')
    if matching and not prior:
        raise Fault('CHANGE_CONFLICT', 'Link the prior rejection and provide new evidence')


def create(db, req):
    d = req['data']
    for sid in d['source_ids']:
        if not db.execute('SELECT 1 FROM source_state WHERE source_id=? AND current_parse_revision IS NOT NULL', (sid,)).fetchone():
            raise Fault('NO_READABLE_PARSE', 'Draft source is not readable')
    draft = dict(draft_id=new_id('draft'), revision=1, target_kind=d['target_kind'], workspace_id=req['workspace_id'],
                 sources=d['source_ids'], entries=[entry(c) for c in d['changes']], mapping={}, receipts={})
    for c in d['changes']:
        rejection_check(db, c, draft)
    engine.projected(db, draft)
    db.execute('INSERT INTO drafts VALUES(?,?,?,?)', (draft['draft_id'], draft['target_kind'], 1, now()))
    persist(db, draft)
    return dict(draft_id=draft['draft_id'], revision=1, change_id_map=[dict(client_change_id=c['change_id'], change_id=c['change_id']) for c in d['changes']])


def patch(db, req):
    d = req['data']; draft = get(db, d['draft_id'])
    if d['expected_revision'] != draft['revision']:
        raise Fault('VERSION_CONFLICT', 'Draft changed')
    indexed = {e['change']['change_id']: e for e in draft['entries']}
    edited = set()
    for action in d['actions']:
        op = action['op']
        if op in ('append_change', 'replace_change'):
            c = action['change']
            validate(c, 'WikiChange' if draft['target_kind'] == 'experience' else 'ProfileChange')
            edited.add(c['change_id'])
            if op == 'append_change':
                if c['change_id'] in indexed:
                    raise Fault('CHANGE_CONFLICT', 'Change ID already exists')
                e = entry(c); draft['entries'].append(e); indexed[c['change_id']] = e
            else:
                e = indexed.get(action['change_id'])
                if not e or e['status'] != 'pending' or c['change_id'] != action['change_id']:
                    raise Fault('CHANGE_CONFLICT', 'Only pending changes can be replaced with the same ID')
                if e['change'].get('client_ref') != c.get('client_ref'):
                    raise Fault('CHANGE_CONFLICT', 'Client reference identity cannot be renamed')
                if e['edit_origin'] == 'user' and engine.logical(e['change'], {}) != engine.logical(c, {}):
                    old_refs = {dump(r) for r in refs(e['change'])}
                    last_user = max((db.execute("SELECT coalesce(max(rowid),0) FROM sources WHERE source_id=? AND kind='user_text'", (r['source_id'],)).fetchone()[0] for r in refs(e['change'])), default=0)
                    new_user = [r for r in refs(c) if dump(r) not in old_refs and db.execute("SELECT 1 FROM sources WHERE source_id=? AND kind='user_text' AND rowid>?", (r['source_id'], last_user)).fetchone()]
                    if not new_user:
                        raise Fault('CHANGE_CONFLICT', 'Human correction requires new user evidence to replace')
                e['change'] = deepcopy(c)
                if any(db.execute("SELECT 1 FROM sources WHERE source_id=? AND kind='user_text'", (r['source_id'],)).fetchone() for r in refs(c)):
                    e['edit_origin'] = 'user'
        elif op == 'lift_exclusion':
            source_ref(db, action['user_instruction_ref'], user=True)
            row = db.execute("SELECT * FROM decisions WHERE decision_id=? AND scope='persistent'", (action['decision_id'],)).fetchone()
            if not row:
                raise Fault('REFERENCE_MISMATCH', 'Persistent exclusion not found')
            db.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?)', (new_id('decision'), draft['draft_id'], row['change_id'], 'lift', row['target_key'], row['content_key'], '[]', dump(action['user_instruction_ref']), action['reason'], row['decision_id'], now()))
        else:
            e = indexed.get(action['change_id'])
            if not e or e['status'] != 'pending':
                raise Fault('CHANGE_CONFLICT', 'Change is not pending')
            if op == 'reject_change':
                source_ref(db, action['user_instruction_ref'], user=True)
                did = new_id('decision'); target, content = decision_keys(e['change'], draft)
                draft.setdefault('decision_contexts', {})[did] = dict(
                    mapping=deepcopy(draft['mapping']),
                    entries=[dict(change=deepcopy(v['change'])) for v in draft['entries']])
                db.execute('INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?)', (did, draft['draft_id'], action['change_id'], action['scope'], target, content,
                    dump([dump(r) for r in refs(e['change'])]), dump(action['user_instruction_ref']), action['reason'], None, now()))
                e['decision_ids'].append(did); e['status'] = 'rejected'
            else:
                e['status'] = 'cancelled'
    for cid in edited:
        if indexed[cid]['status'] == 'pending':
            rejection_check(db, indexed[cid]['change'], draft)
    draft['revision'] += 1
    engine.projected(db, draft)
    return persist(db, draft)


def warnings(db, kind, targets):
    found = []
    for r in db.execute('SELECT * FROM pending_change_targets WHERE target_kind=?', (kind,)):
        if r['target_id'] in targets:
            actual = targets[r['target_id']]
            if r['expected_revision'] != actual:
                found.append(dict(draft_id=r['draft_id'], change_id=r['change_id'], expected_revision=r['expected_revision'], actual_revision=actual))
    return [dict(code='PENDING_CHANGES_NEED_REBASE', message='Pending proposals retain their content and require rereading', related_refs=[],
                 observed_change_sequence=sequence(db), observed_at=now(), observation_scope='commit_snapshot', pending_changes=found)] if found else []


def commit(db, req, hook):
    d = req['data']; direct = req['command'] != 'draft confirm'
    if direct:
        kind = 'profile' if req['command'] == 'profile update' else 'experience'
        draft = dict(draft_id='direct_' + req['request_id'], revision=1, target_kind=kind, workspace_id=req['workspace_id'],
                     sources=[], entries=[entry(c) for c in d['changes']], mapping={}, receipts={})
        selected = {c['change_id'] for c in d['changes']}; auth = d['direct_authorization']
        if selected != set(auth['authorized_change_ids']):
            raise Fault('APPROVAL_CONTENT_MISMATCH', 'Direct instruction scope differs')
        source_ref(db, dict(source_id=auth['source_id'], **auth['instruction_ref']), user=True)
        for c in d['changes']:
            same = c['expected_profile_revision'] == d['expected_revision'] if kind == 'profile' else (c['target'].get('experience_id') == d['experience_id'] and c['target'].get('expected_revision') == d['expected_revision'])
            if not same:
                raise Fault('REFERENCE_MISMATCH', 'Outer and inner update targets differ')
    else:
        draft = get(db, d['draft_id']); kind = draft['target_kind']
        if draft['revision'] != d['expected_revision']:
            raise Fault('VERSION_CONFLICT', 'Draft changed')
        selected = set(d['change_ids']); auth = d['approval']
        row = db.execute("SELECT 1 FROM sources s JOIN source_state st USING(source_id) WHERE s.source_id=? AND s.kind='user_text' AND st.current_parse_revision IS NOT NULL", (auth['source_id'],)).fetchone()
        if not row:
            raise Fault('REFERENCE_MISMATCH', 'Approval must reference a readable user statement')
    fps, bs, stale, changes, edges, order, baseline = engine.projected(db, draft)
    indexed = {e['change']['change_id']: e for e in draft['entries']}
    if not selected <= changes.keys() or any(indexed[c]['status'] != 'pending' for c in selected):
        raise Fault('CHANGE_CONFLICT', 'Selected changes must exist and be pending')
    if not direct:
        approved = {x['change_id']: x['content_fingerprint'] for x in auth['reviewed_changes']}
        if len(approved) != len(auth['reviewed_changes']) or any(approved.get(cid) != fps[cid] for cid in selected):
            raise Fault('APPROVAL_CONTENT_MISMATCH', 'Reviewed content or dependency context changed')
    for cid in selected:
        rejection_check(db, changes[cid], draft)
        if any(dep not in selected and indexed[dep]['status'] != 'committed' for dep in edges[cid]):
            raise Fault('DEPENDENCY_NOT_SATISFIED', 'Selected changes are not dependency-closed')
        c = changes[cid]; obj = baseline.get(engine.target_key(c, draft['mapping']))
        expected = c.get('expected_profile_revision', c.get('target', {}).get('expected_revision'))
        if obj is not None and c['operation'] != 'create_experience':
            if expected is None or expected != obj['revision']:
                raise Fault('VERSION_CONFLICT', 'Target changed; rebase the selected proposal')
    mapping = deepcopy(draft['mapping'])
    for cid in order:
        if cid in selected and 'client_ref' in changes[cid]:
            c = changes[cid]
            mapping[c['client_ref']] = new_id('exp' if c['operation'] == 'create_experience' else ('item' if c['operation'] == 'add_item' else 'fact'))
    state = deepcopy(baseline); touched, changed_items = {}, []
    for cid in order:
        if cid not in selected:
            continue
        c = changes[cid]; key = engine.target_key(c, mapping)
        touched.setdefault(key, baseline.get(key, {}).get('revision', 0))
        engine.apply(db, state, c, mapping)
        if kind == 'profile':
            changed_items.append(c.get('item_id', mapping.get(c.get('client_ref'))))
    aid, mid = new_id('authorization'), new_id('mutation'); seq = sequence(db) + 1
    effects = [{'id': key, 'before': rev, 'after': rev + 1} for key, rev in touched.items()]
    db.execute('INSERT INTO authorizations VALUES(?,?,?,?,?,?)', (aid, auth['source_id'], 'direct' if direct else 'reviewed', dump(auth), dump({c: fps[c] for c in selected}), now()))
    db.execute('INSERT INTO mutations VALUES(?,?,?,?,?,?,?)', (mid, req['request_id'], aid, kind, dump(effects), seq, now()))
    versions, profile_revision = [], None
    for key, expected in touched.items():
        if kind == 'experience':
            wiki.save_experience(db, state[key], expected, mid)
            versions.append(dict(experience_id=key, revision=expected + 1))
        else:
            wiki.save_profile(db, state[key]['items'], expected, mid)
            profile_revision = expected + 1
        hook('wiki_version_written')
    db.execute('UPDATE workspace_meta SET change_sequence=?', (seq,))
    if not direct:
        draft['mapping'] = mapping
        for cid in selected:
            indexed[cid]['status'] = 'committed'; indexed[cid]['mutation_id'] = mid
            indexed[cid]['content_fingerprint'] = fps[cid]
            draft['receipts'][cid] = dict(fingerprint=fps[cid], mutation_id=mid, effect=logical_effect(changes[cid], state, mapping), mapping=deepcopy(mapping))
        draft['revision'] += 1
        persist(db, draft)
        data = dict(mutation_id=mid, draft_id=draft['draft_id'], draft_revision=draft['revision'], committed_change_ids=[c for c in order if c in selected],
                    experience_versions=versions, profile_revision=profile_revision,
                    remaining_pending_change_ids=[e['change']['change_id'] for e in draft['entries'] if e['status'] == 'pending'],
                    client_ref_map=[dict(client_ref=k, id=v) for k, v in mapping.items()])
    elif kind == 'experience':
        data = dict(experience_id=d['experience_id'], revision=versions[0]['revision'], mutation_id=mid)
    else:
        data = dict(profile_revision=profile_revision, mutation_id=mid, changed_item_ids=list(dict.fromkeys(changed_items)))
    response = success(req, data)
    response['warnings'] = warnings(db, kind, {k: v + 1 for k, v in touched.items()})
    hook('wiki_before_receipt')
    return response


def logical_effect(change, state, mapping):
    return engine.logical(state[engine.target_key(change, mapping)], mapping)
