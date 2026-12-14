"""Two public ingestion boundaries; reuse the versioned storage primitives.

The CLI returns a host interaction request, not a claim that a person saw it.
The host must present the returned review and supply the actual user response.
"""
from contextlib import closing
from copy import deepcopy
import sqlite3

from . import drafts, wiki
from .ingestion_common import load, refs, sequence
from .protocol import Fault, fingerprint, success, validate
from .sources import Sources
from .store import receipt, replay, transaction


SUPPORTED = {'ingestion review', 'ingestion commit'}
def source_request(parent, data, suffix):
    # Retain the historical ledger discriminator for idempotent recovery.
    # There is no command registry, dispatcher or wire contract for this label.
    return dict(api_version='1', command='source import', workspace_id=parent['workspace_id'],
                request_id='ing_' + fingerprint([parent['request_id'], suffix])[7:47], data=data)


def import_sources(ws, req):
    aliases, results = {}, []
    for i, item in enumerate(req['data'].get('sources', [])):
        if item['key'] in aliases:
            raise Fault('INVALID_INPUT', 'Source keys must be unique')
        sub = source_request(req, item['input'], ['source', i])
        result = Sources(ws).import_source(sub)['data']
        aliases[item['key']] = result['source_id']
        results.append(dict(key=item['key'], **result))
    return aliases, results


def resolve(db, value, aliases):
    """Resolve a verbatim quotation to one immutable source block."""
    if isinstance(value, list):
        return [resolve(db, v, aliases) for v in value]
    if not isinstance(value, dict):
        return value
    if 'source_key' in value:
        if set(value) - {'source_key', 'quote', 'relation'} or not value.get('quote'):
            raise Fault('INVALID_INPUT', 'Source shorthand requires a nonempty verbatim quote')
        sid = aliases.get(value['source_key'])
        if sid is None:
            raise Fault('REFERENCE_MISMATCH', 'Unknown source key')
        rows = db.execute('SELECT b.* FROM source_blocks b JOIN source_state s ON '
                          'b.source_id=s.source_id AND b.parse_revision=s.current_parse_revision '
                          'WHERE b.source_id=?', (sid,)).fetchall()
        matches = [r for r in rows if value['quote'] in r['text']]
        if len(matches) != 1:
            raise Fault('REFERENCE_MISMATCH', 'Quotation must identify exactly one source block; use a full SourceRef')
        row = matches[0]
        result = dict(source_id=sid, parse_revision=row['parse_revision'], block_id=row['block_id'], quote=value['quote'])
        if 'relation' in value:
            result['relation'] = value['relation']
        return result
    return {k: resolve(db, v, aliases) for k, v in value.items()}


def context(db):
    """Disposable read view for host file reading/search; SQLite stays authoritative."""
    rev, items = wiki.profile(db)
    return dict(observed_change_sequence=sequence(db),
                experiences=[wiki.experience(db, r[0]) for r in db.execute('SELECT experience_id FROM experience_heads ORDER BY experience_id')],
                profile=dict(revision=rev, items=items),
                drafts=[drafts.view(db, drafts.get(db, r[0])) for r in db.execute('SELECT draft_id FROM drafts ORDER BY draft_id')],
                decisions=[dict(r) for r in db.execute('SELECT * FROM decisions ORDER BY rowid')],
                sources=[dict(r) for r in db.execute('SELECT * FROM sources ORDER BY rowid')],
                source_blocks=[dict(r) for r in db.execute('SELECT * FROM source_blocks ORDER BY source_id,parse_revision,block_id')])


def display(views):
    lines = ['请审核以下经历或档案变更。可确认全部、指定条目，或说明需要修改/拒绝的内容。']
    labels = dict(metadata='经历信息',body='经历内容',background='背景',limitations='限制',
                  type='类型',title='名称',organization='组织',role='角色',start_date='开始时间',
                  end_date='结束时间',is_current='是否仍在进行',details='补充信息',product_line='产品线',
                  project_type='项目性质',text='工作事实',kind='事实类别',contribution='贡献归属',
                  completion_status='完成状态',status='状态',fields='档案字段',institution='学校',
                  degree='学历',major='专业',name='名称',level='级别',issuer='颁发机构',date='日期',
                  score='成绩',section='档案类别',fact='工作事项',facts='工作事项',education_label='所属学历',
                  gpa='平均绩点',ranking='排名',ranking_scope='排名范围')
    operations = dict(create_experience='新增经历',update_metadata='修改经历信息',add_fact='新增工作事实',
                      update_fact='修改工作事实',remove_fact='移除工作事实',restore_fact='恢复工作事实',
                      archive_experience='归档经历',restore_experience='恢复经历',link_source='补充来源',
                      add_item='新增档案条目',update_fields='修改档案字段',remove_item='移除档案条目')
    values = dict(project='项目',internship='实习',campus='校园',individual='本人',team='团队',unknown='未知',
                  planned='计划',in_progress='进行中',completed='已完成',active='有效',removed='已移除',
                  archived='已归档',action='行动',result='结果',education='教育',skills='技能',basic='基本信息',
                  courses='课程',awards='荣誉')

    def fields(obj, prefix=''):
        for key, value in obj.items():
            if key in ('evidence', 'field_evidence', 'derived_terms', 'experience_id', 'fact_id', 'item_id', 'revision',
                       'kind', 'contribution', 'completion_status'):
                continue
            label = labels.get(key, key)
            if isinstance(value, dict):
                yield from fields(value, prefix + label + ' / ')
            elif isinstance(value, list):
                if not value:
                    yield '  ' + prefix + label + '：无'
                for item in value:
                    if isinstance(item, dict):
                        yield from fields(item, prefix + label + ' / ')
                    else:
                        yield '  ' + prefix + label + '：' + str(item)
            else:
                shown = '未知' if value is None else ('是' if value is True else ('否' if value is False else str(value)))
                if key in ('type', 'kind', 'contribution', 'completion_status', 'status', 'section'):
                    shown = values.get(shown, shown)
                yield '  ' + prefix + label + '：' + shown

    index = 0
    for view in views:
        lines.append('\n' + ('经历' if view['target_kind'] == 'experience' else '个人档案') + '：')
        for entry in view['changes']:
            if entry['status'] != 'pending':
                continue
            change = entry['change']
            index += 1
            lines.append('\n' + str(index) + '. ' + operations.get(change['operation'], change['operation']))
            if entry.get('before_summary'):
                before = load(entry['before_summary'])
                if isinstance(before, dict):
                    lines.append('  修改前/所属背景：')
                    lines.extend(fields(before))
            proposed = change.get('proposed', change.get('fields', {}))
            # Show business content without internal fact classification labels.
            # Do not let a model-supplied summary conceal the proposed facts.
            if proposed:
                lines.append('  拟保存内容：')
            lines.extend(fields(proposed))
            for key in ('section', 'reason', 'field_path'):
                if key in change:
                    lines.extend(fields({key:change[key]}))
    return '\n'.join(lines)


def packet(req, views, sources):
    if any(v['needs_rebase'] for v in views):
        raise Fault('VERSION_CONFLICT', 'Candidate targets changed; revise against the current context')
    pending = any(e['status'] == 'pending' for v in views for e in v['changes'])
    return dict(review_id=req['request_id'], review_fingerprint=fingerprint(views),
                state='awaiting_review' if pending else 'needs_candidate',
                requires_user_response=pending,
                next_action='request_user_review' if pending else 'read_context_and_prepare_candidate',
                display=display(views) if pending else '', drafts=views, sources=sources,
                authorization_boundary='Host must obtain an actual user response; this CLI does not authenticate a human.')


def review(ws, req):
    # A whole-request replay must precede any source import (including changed
    # payloads). Inner imports have stable IDs for crash recovery before receipt.
    with closing(ws.db(readonly=True)) as db:
        old = replay(db, req)
        if old:
            return old
    aliases, source_results = import_sources(ws, req)
    with closing(ws.db()) as db, transaction(db):
        old = replay(db, req)
        if old:
            return old
        specs = resolve(db, req['data'].get('drafts', []), aliases)
        views = []
        for i, spec in enumerate(specs):
            if 'draft_id' not in spec:
                data = dict(target_kind=spec['target_kind'], changes=spec['changes'],
                            source_ids=sorted(set(aliases.values()) | set(spec.get('source_ids', [])) |
                                              {r['source_id'] for r in refs(spec['changes'])}))
                validate(data, 'CandidateInput')
                did = drafts.create(db, req['workspace_id'], data)['draft_id']
            else:
                did = spec['draft_id']
                if 'actions' in spec:
                    validate(spec, 'CandidatePatch')
                    drafts.patch(db, spec)
            views.append(drafts.view(db, drafts.get(db, did)))
        if len({v['draft_id'] for v in views}) != len(views):
            raise Fault('INVALID_INPUT', 'A review cannot repeat the same draft')
        if sum(v['target_kind'] == 'profile' for v in views) > 1:
            raise Fault('INVALID_INPUT', 'Combine profile changes into one draft')
        result = success(req, packet(req, views, source_results))
        validate(result, 'ingestion_review_response')
        receipt(db, req, result)
    return result


def commit(ws, req):
    data = req['data']
    with closing(ws.db(readonly=True)) as db:
        old = replay(db, req)
        if old:
            return old
        row = db.execute("SELECT response_json FROM requests WHERE request_id=? AND command='ingestion review'", (data['review_id'],)).fetchone()
        if not row:
            raise Fault('RESOURCE_NOT_FOUND', 'Review receipt not found')
        reviewed = load(row[0])['data']
        if reviewed['state'] != 'awaiting_review' or data['review_fingerprint'] != reviewed['review_fingerprint']:
            raise Fault('APPROVAL_CONTENT_MISMATCH', 'Confirmation does not match an awaiting review')
    # Preserve the actual response even when subsequent Wiki validation fails.
    sub = source_request(req, dict(kind='user_statement', text=data['user_response'], title='用户审核确认原话'), 'approval')
    sid = Sources(ws).import_source(sub)['data']['source_id']
    with closing(ws.db()) as db, transaction(db):
        old = replay(db, req)
        if old:
            return old
        selected = data.get('approved')
        if selected is None:
            selected = [dict(draft_id=v['draft_id'], change_ids=[e['change']['change_id'] for e in v['changes'] if e['status'] == 'pending']) for v in reviewed['drafts']]
        if not selected or len({s['draft_id'] for s in selected}) != len(selected):
            raise Fault('INVALID_INPUT', 'Confirmation requires unique nonempty selections')
        by_id = {v['draft_id']: v for v in reviewed['drafts']}
        results, warnings = [], []
        for i, selection in enumerate(selected):
            view = by_id.get(selection['draft_id'])
            if view is None or not selection['change_ids']:
                raise Fault('APPROVAL_CONTENT_MISMATCH', 'Selection is outside the review')
            current = drafts.view(db, drafts.get(db, view['draft_id']))
            if current['revision'] != view['revision']:
                raise Fault('VERSION_CONFLICT', 'Candidate changed since review; submit it for review again')
            approval = dict(kind='draft_changes', source_id=sid, fingerprint_version='1',
                            reviewed_changes=[dict(change_id=e['change']['change_id'], content_fingerprint=e['content_fingerprint'])
                                              for e in view['changes'] if e['status'] == 'pending' and e['change']['change_id'] in selection['change_ids']],
                            audit=dict(reviewed_draft_revision=view['revision']))
            selected_data = dict(draft_id=view['draft_id'], expected_revision=view['revision'],
                                 change_ids=selection['change_ids'], approval=approval)
            validate(selected_data, 'CandidateCommit')
            mutation_request_id = 'ing_' + fingerprint([req['request_id'], 'commit', i])[7:47]
            committed = drafts.commit(db, mutation_request_id, selected_data, ws.hook)
            results.append(committed['data'])
            warnings.extend(committed['warnings'])
        result = success(req, dict(state='committed', review_id=data['review_id'], results=results,
                                   observed_change_sequence=sequence(db)))
        result['warnings'] = warnings
        validate(result, 'ingestion_commit_response')
        receipt(db, req, result)
        ws.hook('ingestion_commit_before_receipt_commit')
    return result


def dispatch(ws, req):
    if ws.identity(req['workspace_id'])['schema_version'] < 2:
        raise Fault('SCHEMA_INCOMPATIBLE', 'Ingestion requires schema 2 or later')
    result = review(ws, req) if req['command'] == 'ingestion review' else commit(ws, req)
    result = deepcopy(result)
    for source in result['data'].get('sources', []):
        source.pop('can_reparse', None)  # Normalize old receipts without changing their stored history.
    # A derived read view can always be regenerated by replaying either command.
    # Its failure does not erase or misreport an already committed transaction.
    try:
        with closing(ws.db(readonly=True)) as db, transaction(db, write=False):
            value = context(db)
        member = '.staging/ingestion/context-' + fingerprint(value)[7:] + '.json'
        ws.write_json(member, value, pretty=True)
        result = deepcopy(result)
        result['data']['context_path'] = ws.relative + '/' + member
    except (OSError, sqlite3.Error, Fault):
        result = deepcopy(result)
        result['data']['context_path'] = None
    return result
