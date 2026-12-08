import base64
import unicodedata

from .protocol import Fault, canonical, fingerprint, strict_load


def dump(value):
    return canonical(value).decode()


def load(value):
    return strict_load(value.encode())


def norm(text):
    return unicodedata.normalize('NFKC', text).casefold()


def sequence(db):
    return db.execute('SELECT change_sequence FROM workspace_meta').fetchone()[0]


def page(items, data, binding, default=20):
    key = fingerprint({k: v for k, v in data.items() if k != 'cursor'})
    offset = 0
    if data.get('cursor'):
        try:
            cursor = strict_load(base64.urlsafe_b64decode(data['cursor']))
            if cursor['key'] != key or cursor['binding'] != binding:
                raise Fault('CURSOR_STALE', 'Query or source version changed')
            offset = cursor['offset']
            if type(offset) is not int or not 0 <= offset <= len(items):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise Fault('INVALID_INPUT', 'Invalid cursor')
    limit = data.get('limit', default)
    end = offset + limit
    cursor = base64.urlsafe_b64encode(canonical(dict(key=key, binding=binding, offset=end))).decode() if end < len(items) else None
    return dict(items=items[offset:end], next_cursor=cursor, truncated=cursor is not None)


def source_ref(db, ref, user=False):
    row = db.execute('SELECT b.text,s.kind FROM source_blocks b JOIN sources s USING(source_id) WHERE b.source_id=? AND b.parse_revision=? AND b.block_id=?',
        (ref['source_id'], ref['parse_revision'], ref['block_id'])).fetchone()
    if not row or (user and row['kind'] != 'user_text'):
        raise Fault('REFERENCE_MISMATCH', 'Source block or user instruction missing')
    text = row['text']
    if 'range' in ref:
        start, end = ref['range']['start'], ref['range']['end']
        if not 0 <= start < end <= len(text):
            raise Fault('REFERENCE_MISMATCH', 'Source range differs')
        text = text[start:end]
        if 'quote' in ref and text != ref['quote']:
            raise Fault('REFERENCE_MISMATCH', 'Source range quote differs')
    elif 'quote' in ref and ref['quote'] not in text:
        raise Fault('REFERENCE_MISMATCH', 'Source quote differs')


def refs(value):
    if isinstance(value, dict):
        if all(k in value for k in ('source_id', 'parse_revision', 'block_id')):
            yield value
        else:
            for child in value.values():
                yield from refs(child)
    elif isinstance(value, list):
        for child in value:
            yield from refs(child)


def evidence(db, value):
    for ref in refs(value):
        source_ref(db, ref)
