"""Shared experience/profile change engine and dependency-projected approvals."""
from copy import deepcopy

from .ingestion_common import dump, load, evidence, source_ref, refs, norm
from .protocol import Fault, fingerprint, validate
from . import wiki


def target_key(change, mapping=None):
    mapping = mapping or {}
    if 'section' in change:
        return 'personal'
    t = change.get('target', {})
    ref = t.get('experience_ref', change.get('client_ref'))
    return t.get('experience_id') or mapping.get(ref, 'virtual_' + str(ref))


def graph(entries):
    changes = {v['change']['change_id']: v['change'] for v in entries}
    if len(changes) != len(entries):
        raise Fault('CHANGE_CONFLICT', 'Duplicate change ID')
    creators = {}
    for cid, c in changes.items():
        if 'client_ref' in c:
            if c['client_ref'] in creators:
                raise Fault('CHANGE_CONFLICT', 'Duplicate client reference')
            creators[c['client_ref']] = cid
    edges = {}
    for cid, c in changes.items():
        deps = set(c.get('depends_on', []))
        for field, kind in [('experience_ref', 'create_experience'), ('fact_ref', 'add_fact')]:
            ref = c.get('target', {}).get(field)
            if ref:
                if ref not in creators or changes[creators[ref]]['operation'] != kind:
                    raise Fault('DEPENDENCY_NOT_SATISFIED', 'Missing or wrong-type client reference')
                deps.add(creators[ref])
        if not deps <= changes.keys():
            raise Fault('DEPENDENCY_NOT_SATISFIED', 'Unknown dependency')
        edges[cid] = deps
    order, done = [], set()
    while len(done) < len(changes):
        ready = [cid for cid in changes if cid not in done and edges[cid] <= done]
        if not ready:
            raise Fault('DEPENDENCY_CYCLE', 'Change dependency cycle')
        order.extend(ready); done.update(ready)
    return changes, edges, order


def closure(cid, edges):
    result, pending = set(), list(edges[cid])
    while pending:
        dep = pending.pop()
        if dep not in result:
            result.add(dep); pending.extend(edges[dep])
    return result


def initial(db, changes, mapping):
    state = {}
    for c in changes.values():
        key = target_key(c, mapping)
        if key in state:
            continue
        if key == 'personal':
            revision, items = wiki.profile(db)
            state[key] = dict(revision=revision, items=items)
        elif not key.startswith('virtual_'):
            state[key] = wiki.experience(db, key)
    return state


def logical(value, mapping):
    reverse = {v: 'virtual_' + k for k, v in mapping.items()}
    if isinstance(value, str):
        return reverse.get(value, value)
    if isinstance(value, list):
        return [logical(v, mapping) for v in value]
    if isinstance(value, dict):
        return {k: logical(v, mapping) for k, v in value.items() if k not in ('revision', 'expected_revision', 'expected_profile_revision')}
    return value


def before(state, c, mapping):
    obj = state.get(target_key(c, mapping))
    op = c['operation']
    if op == 'create_experience':
        return None
    if 'section' in c:
        if op == 'add_item':
            return dict(section=c['section'])
        item = next((i for i in obj['items'] if i['item_id'] == c['item_id']), None)
        if not item:
            raise Fault('REFERENCE_MISMATCH', 'Profile target missing')
        if op == 'update_fields':
            return dict(item_id=item['item_id'], section=item['section'], status=item['status'],
                        fields={k: item['fields'].get(k) for k in c['fields']},
                        evidence={k: item['field_evidence'].get(k) for k in c['fields']})
        return item
    if not obj:
        raise Fault('DEPENDENCY_NOT_SATISFIED', 'Target is not created')
    context = dict(metadata=obj['metadata'], background=obj['body']['background'],
                   limitations=obj['body']['limitations'], status=obj['status'], field_evidence=obj['body']['field_evidence'])
    if 'details' in obj['body']:
        context['details'] = obj['body']['details']
    if op in ('archive_experience', 'restore_experience'):
        return obj
    if op == 'update_metadata':
        p = c['proposed']
        result = dict(status=obj['status'], metadata={k: obj['metadata'][k] for k in p.get('metadata', {})},
                    body={k: obj['body'][k] for k in ('background', 'limitations') if k in p},
                    evidence={k: obj['body']['field_evidence'].get(k) for k in p['field_evidence']})
        if 'details' in p:
            result['details'] = {k: obj['body'].get('details', {}).get(k) for k in p['details']}
        return result
    t = c.get('target', {})
    fid = t.get('fact_id') or mapping.get(t.get('fact_ref'), 'virtual_' + str(t.get('fact_ref')))
    if op in ('update_fact', 'remove_fact', 'restore_fact') or ('fact_id' in t or 'fact_ref' in t):
        fact = next((f for f in obj['body']['facts'] if f['fact_id'] == fid), None)
        if not fact:
            raise Fault('REFERENCE_MISMATCH', 'Fact does not belong to target experience')
        context['fact'] = fact
    return context


def apply(db, state, c, mapping):
    """Apply to private in-memory projection; SQL writes happen only after validation."""
    op, p = c['operation'], c.get('proposed', {})
    key = target_key(c, mapping)
    evidence(db, c)
    if op == 'create_experience':
        if key in state:
            raise Fault('CHANGE_CONFLICT', 'Create target already exists')
        wiki.covered(db, {**p['metadata'], **{'details/'+k:v for k,v in p.get('details', {}).items()},
                         'background': p['background'], 'limitations': p['limitations']}, p['field_evidence'])
        wiki.dates(p['metadata'])
        state[key] = dict(experience_id=key, revision=0, status='active', metadata=deepcopy(p['metadata']),
                          body=dict(background=p['background'], limitations=deepcopy(p['limitations']), field_evidence=deepcopy(p['field_evidence']), facts=[]))
        if 'details' in p:
            state[key]['body']['details'] = deepcopy(p['details'])
        return
    obj = state.get(key)
    if obj is None:
        raise Fault('DEPENDENCY_NOT_SATISFIED', 'Target not available')
    if 'section' in c:
        if op == 'add_item':
            wiki.covered(db, c['fields'], c['field_evidence'])
            iid = mapping.get(c['client_ref'], 'virtual_' + c['client_ref'])
            if any(i['item_id'] == iid for i in obj['items']):
                raise Fault('CHANGE_CONFLICT', 'Item already exists')
            obj['items'].append(dict(item_id=iid, section=c['section'], status='active', fields=deepcopy(c['fields']), field_evidence=deepcopy(c['field_evidence'])))
        else:
            item = next((i for i in obj['items'] if i['item_id'] == c['item_id']), None)
            if not item or item['section'] != c['section'] or item['status'] != 'active':
                raise Fault('REFERENCE_MISMATCH', 'Profile item missing, removed, or wrong section')
            if op == 'remove_item':
                item['status'] = 'removed'
            else:
                wiki.covered(db, c['fields'], c['field_evidence'])
                item['fields'].update(deepcopy(c['fields']))
                for k in c['fields']:
                    item['field_evidence'].pop(k, None)
                item['field_evidence'].update(deepcopy(c['field_evidence']))
        for item in obj['items']:
            validate(item, 'ProfileItem'); wiki.dates(item['fields'])
        if sum(i['section'] == 'basic' and i['status'] == 'active' for i in obj['items']) > 1:
            raise Fault('CHANGE_CONFLICT', 'Multiple basic profile entries')
        return
    if obj['status'] == 'archived' and op != 'restore_experience':
        raise Fault('CHANGE_CONFLICT', 'Restore archived experience explicitly first')
    if op in ('archive_experience', 'restore_experience'):
        wanted = 'archived' if op == 'archive_experience' else 'active'
        if obj['status'] == wanted:
            raise Fault('CHANGE_CONFLICT', 'Experience already has requested state')
        obj['status'] = wanted
    elif op == 'update_metadata':
        fields = {**p.get('metadata', {}), **{'details/'+k:v for k,v in p.get('details', {}).items()},
                  **{k: p[k] for k in ('background', 'limitations') if k in p}}
        wiki.covered(db, fields, p['field_evidence'])
        obj['metadata'].update(deepcopy(p.get('metadata', {})))
        for k in ('background', 'limitations'):
            if k in p:
                obj['body'][k] = deepcopy(p[k])
        if 'details' in p:
            obj['body'].setdefault('details', {}).update(deepcopy(p['details']))
        for k in fields:
            obj['body']['field_evidence'].pop(k, None)
        obj['body']['field_evidence'].update(deepcopy(p['field_evidence']))
        validate(obj['metadata'], 'ExperienceMetadata'); wiki.dates(obj['metadata'])
    elif op == 'add_fact':
        if not any(e['relation'] == 'supports' for e in p['evidence']):
            raise Fault('REFERENCE_MISMATCH', 'Fact requires supporting evidence')
        same = next((f for f in obj['body']['facts'] if all(norm(f[k]) == norm(p[k]) if isinstance(p[k], str) else f[k] == p[k] for k in ('text', 'kind', 'contribution', 'completion_status', 'limitations'))), None)
        if same:
            if same['status'] == 'removed':
                raise Fault('CHANGE_CONFLICT', 'Removed fact requires explicit restore')
            mapping[c['client_ref']] = same['fact_id']
            same['evidence'] = list({dump(e): e for e in same['evidence'] + p['evidence']}.values())
        else:
            obj['body']['facts'].append(dict(fact_id=mapping.get(c['client_ref'], 'virtual_' + c['client_ref']), status='active', **deepcopy(p)))
    elif op == 'link_source' and not ('fact_id' in c['target'] or 'fact_ref' in c['target']):
        field = c['field_path']
        if field not in {**obj['metadata'], **{'details/'+k:v for k,v in obj['body'].get('details', {}).items()},
                         'background': None, 'limitations': None}:
            raise Fault('REFERENCE_MISMATCH', 'Unknown metadata evidence path')
        old = obj['body']['field_evidence'].get(field, [])
        obj['body']['field_evidence'][field] = list({dump(e): e for e in old + c['evidence']}.values())
    else:
        t = c['target']
        fid = t.get('fact_id') or mapping.get(t.get('fact_ref'), 'virtual_' + str(t.get('fact_ref')))
        f = next((f for f in obj['body']['facts'] if f['fact_id'] == fid), None)
        if not f or (f['status'] == 'removed' and op != 'restore_fact'):
            raise Fault('REFERENCE_MISMATCH', 'Fact missing or removed')
        if op == 'remove_fact':
            f['status'] = 'removed'
        elif op == 'restore_fact':
            if f['status'] != 'removed':
                raise Fault('CHANGE_CONFLICT', 'Fact is already active')
            f['status'] = 'active'
        elif op == 'link_source':
            if c['field_path'] not in ('evidence', 'text'):
                raise Fault('REFERENCE_MISMATCH', 'Invalid fact evidence path')
            f['evidence'] = list({dump(e): e for e in f['evidence'] + c['evidence']}.values())
        else:
            if set(p) - {'evidence'} and 'evidence' not in p:
                raise Fault('REFERENCE_MISMATCH', 'Changed fact requires explicit supporting evidence')
            f.update(deepcopy(p))
            if not any(e['relation'] == 'supports' for e in f['evidence']):
                raise Fault('REFERENCE_MISMATCH', 'Fact requires support')


def writes(c, mapping):
    key, op = target_key(c, mapping), c['operation']
    if 'section' in c:
        item = c.get('item_id', c.get('client_ref'))
        return {(key, item, k) for k in c.get('fields', {'*': None})}
    if op in ('archive_experience', 'restore_experience', 'create_experience'):
        return {(key, '*', '*')}
    if op == 'update_metadata':
        return {(key, 'context', k) for k in list(c['proposed'].get('metadata', {})) +
                ['details/'+k for k in c['proposed'].get('details', {})] +
                [k for k in ('background', 'limitations') if k in c['proposed']]}
    t = c.get('target', {})
    return {(key, t.get('fact_id', t.get('fact_ref', c.get('client_ref', 'context'))), '*')}


def projected(db, draft):
    entries = draft['entries']
    changes, edges, order = graph(entries)
    indexed = {e['change']['change_id']: e for e in entries}
    mapping = deepcopy(draft['mapping'])
    baseline = initial(db, changes, mapping)
    pending = [c for c in order if indexed[c]['status'] == 'pending']
    for pos, a in enumerate(pending):
        for b in pending[pos + 1:]:
            if a in closure(b, edges) or b in closure(a, edges):
                continue
            for ka, fa, pa in writes(changes[a], mapping):
                for kb, fb, pb in writes(changes[b], mapping):
                    if ka == kb and (fa == '*' or fb == '*' or fa == fb or (fa == 'context' and 'section' not in changes[b]) or (fb == 'context' and 'section' not in changes[a])) and (pa == '*' or pb == '*' or pa == pb or fa != fb):
                        raise Fault('CHANGE_CONFLICT', 'Overlapping independent changes require explicit dependency')
    fps, befores = {}, {}
    stale = False
    for cid in order:
        c, entry = changes[cid], indexed[cid]
        if entry['status'] == 'committed':
            fps[cid] = draft['receipts'][cid]['fingerprint']
            continue
        if entry['status'] != 'pending':
            continue
        state = deepcopy(baseline)
        localmap = deepcopy(mapping)
        dependencies = closure(cid, edges)
        for dep in order:
            if dep in dependencies:
                if indexed[dep]['status'] not in ('pending', 'committed'):
                    raise Fault('DEPENDENCY_NOT_SATISFIED', 'Dependency was rejected or cancelled')
                if indexed[dep]['status'] == 'pending':
                    apply(db, state, changes[dep], localmap)
        obj = baseline.get(target_key(c, mapping))
        expected = c.get('expected_profile_revision', c.get('target', {}).get('expected_revision'))
        if obj is not None and expected is not None and expected != obj['revision']:
            stale = True
        before_value = deepcopy(before(state, c, localmap))
        befores[cid] = before_value
        material = {k: v for k, v in c.items() if k not in ('reason', 'prior_rejection_id', 'new_evidence_refs')}
        fps[cid] = fingerprint(dict(version='1', workspace_id=draft['workspace_id'], draft_id=draft['draft_id'],
            change=logical(material, localmap), before=logical(before_value, localmap), dependencies={k: fps[k] for k in sorted(edges[cid])}))
        apply(db, state, c, localmap)
    return fps, befores, stale, changes, edges, order, baseline
