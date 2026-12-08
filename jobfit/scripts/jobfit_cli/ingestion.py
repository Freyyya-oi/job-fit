"""Stage 2 dispatcher; every business write and receipt shares a transaction."""
from contextlib import closing

from . import drafts, wiki
from .protocol import Fault, success, validate
from .sources import Sources
from .store import receipt, replay, transaction

SUPPORTED = {'source import', 'source reparse', 'source read', 'source search',
             'draft create', 'draft read', 'draft patch', 'draft confirm',
             'wiki overview', 'wiki search', 'wiki read', 'wiki update', 'wiki history',
             'profile read', 'profile update'}


def dispatch(ws, req):
    if ws.identity(req['workspace_id'])['schema_version'] < 2:
        raise Fault('SCHEMA_INCOMPATIBLE', 'Stage 2 requires explicit workspace upgrade to schema 2')
    c = req['command']
    if c in ('source import', 'source reparse'):
        return Sources(ws).write(req)
    if c in ('source read', 'source search'):
        return Sources(ws).read(req)
    if req['data'].get('context', {}).get('mode') == 'snapshot' and c in ('wiki overview','wiki search','wiki read','profile read'):
        with closing(ws.db(readonly=True)) as db, transaction(db, write=False):
            return success(req, wiki.read(db, req))
    read_only = c in ('draft read', 'wiki history', 'wiki overview')
    with closing(ws.db(readonly=read_only)) as db, transaction(db, write=not read_only):
        if req.get('request_id'):
            old = replay(db, req)
            if old:
                return old
        if c in ('draft confirm', 'wiki update', 'profile update'):
            result = drafts.commit(db, req, ws.hook)
        elif c == 'draft create':
            result = success(req, drafts.create(db, req))
        elif c == 'draft patch':
            result = success(req, drafts.patch(db, req))
        elif c == 'draft read':
            d = req['data']
            result = success(req, drafts.view(db, drafts.get(db, d['draft_id'], d.get('revision')), 'revision' in d))
        else:
            result = success(req, wiki.read(db, req))
        validate(result, c.replace(' ', '_') + '_response')
        if req.get('request_id') and not read_only:
            receipt(db, req, result)
        ws.hook('business_transaction')
    ws.hook('business_commit')
    return result
