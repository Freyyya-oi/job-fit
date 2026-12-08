"""Immutable raw input and versioned parsing, without model calls."""
import io
import os
from contextlib import closing, nullcontext, contextmanager
from datetime import datetime, timedelta, timezone
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path

from .ingestion_common import dump, load, norm, page
from .protocol import Fault, digest, fingerprint, payload_hash, success, validate
from .store import now, receipt, replay, transaction
from .workspace import new_id


def parser_config(suffix, options):
    pid = options.get('parser_id', 'builtin')
    if pid != 'builtin':
        raise Fault('INVALID_INPUT', 'Only builtin parser is supported')
    deps = {}
    for name in (('pypdf',) if suffix == '.pdf' else (('python-docx', 'lxml') if suffix == '.docx' else ())):
        try:
            deps[name] = version(name)
        except PackageNotFoundError:
            deps[name] = 'unavailable'
    return dict(parser_id=pid, parser_version='2' if suffix == '.docx' else '1', suffix=suffix,
                parser_options=dict(max_pages=options.get('max_pages', 1000)), dependencies=deps)


def parse(raw, config):
    blocks, limitations = [], []
    suffix = config['suffix']

    def add(text, locator):
        if text.strip():
            if len(text) > 200000:
                raise ValueError('block too large')
            blocks.append(dict(block_id='b' + str(len(blocks) + 1), locator=locator, text=text))
    try:
        if suffix in ('.txt', '.md', '.csv', '.log', '.text'):
            for i, text in enumerate(raw.decode('utf-8-sig').splitlines(), 1):
                add(text, dict(kind='text', paragraph=i))
        elif suffix == '.pdf':
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(raw))
            maximum = config['parser_options']['max_pages']
            for i, p in enumerate(reader.pages[:maximum], 1):
                text = p.extract_text() or ''
                add(text, dict(kind='pdf', page=i, paragraph=1))
                if not text.strip():
                    limitations.append('no_text_page_' + str(i))
            if len(reader.pages) > maximum:
                limitations.append('max_pages_reached')
        elif suffix == '.docx':
            from docx import Document
            doc = Document(io.BytesIO(raw))
            for i, p in enumerate(doc.paragraphs, 1):
                add(p.text, dict(kind='docx', paragraph=i))
            for t, table in enumerate(doc.tables, 1):
                seen = set()
                for r, row in enumerate(table.rows, 1):
                    for c, cell in enumerate(row.cells, 1):
                        if cell._tc in seen:
                            continue
                        seen.add(cell._tc)
                        add(cell.text, dict(kind='docx', table=t, row=r, column=c))
            limitations.append('text_boxes_headers_footers_images_not_extracted')
        else:
            return [], ['unsupported_format'], 'failed'
        if not blocks:
            return [], limitations + ['no_readable_text_no_ocr'], 'failed'
        return blocks, limitations, 'partial' if limitations else 'complete'
    except Exception as exc:
        # Do not leak parser exceptions containing raw personal text or filenames.
        return [], ['parser_failed_' + type(exc).__name__], 'failed'


class Sources:
    def __init__(self, ws):
        self.ws = ws

    @contextmanager
    def gate(self, req):
        gate = self.ws.gate()
        try:
            gate.__enter__()
        except Fault as exc:
            if exc.code == 'DB_BUSY' and req['command'] == 'source reparse':
                with closing(self.ws.db(readonly=True)) as db:
                    row = db.execute("SELECT 1 FROM parse_attempts WHERE source_id=? AND status='running'", (req['data']['source_id'],)).fetchone()
                if row:
                    raise Fault('REPARSE_IN_PROGRESS', 'A live parser holds the workspace gate') from exc
            raise
        try:
            yield
        finally:
            gate.__exit__(None, None, None)

    def raw(self, db, sid):
        row = db.execute('SELECT * FROM sources WHERE source_id=?', (sid,)).fetchone()
        if not row:
            raise Fault('RESOURCE_NOT_FOUND', 'Source not found')
        if row['kind'] == 'user_text':
            return row['text'].encode(), '.txt'
        path = self.ws.paths.managed(self.ws.relative, row['relative_path'], {'sources'})
        if not path.is_file():
            raise Fault('FILE_MISSING', 'Registered raw source missing')
        raw = path.read_bytes()
        if digest(raw) != row['file_hash']:
            raise Fault('FILE_CORRUPT', 'Raw source hash differs')
        return raw, path.suffix.lower()

    def result(self, db, sid, duplicate):
        state = db.execute('SELECT * FROM source_state WHERE source_id=?', (sid,)).fetchone()
        revision = state['current_parse_revision'] if state else None
        attempt = db.execute('SELECT * FROM parse_attempts WHERE attempt_id=?', (state['latest_attempt_id'],)).fetchone() if state else None
        parsed = db.execute('SELECT * FROM source_parses WHERE source_id=? AND parse_revision=?', (sid, revision)).fetchone()
        limitations = load(parsed['limitations_json']) if parsed else (load(attempt['error_json']) if attempt and attempt['error_json'] else [])
        return dict(source_id=sid, duplicate=duplicate, parse_status=parsed['status'] if parsed else (attempt['status'] if attempt and attempt['status'] == 'failed' else 'pending'),
                    parse_revision=revision, limitations=limitations,
                    can_reparse=True, latest_attempt_id=attempt['attempt_id'] if attempt else None,
                    latest_attempt_status=attempt['status'] if attempt else None)

    def run_parse(self, db, req, sid, expected, options, override=False):
        raw, suffix = self.raw(db, sid)
        config = parser_config(suffix, options)
        key = fingerprint(dict(raw=digest(raw), config=config))
        state = db.execute('SELECT * FROM source_state WHERE source_id=?', (sid,)).fetchone()
        current = state['current_parse_revision'] or 0
        if current != expected:
            raise Fault('VERSION_CONFLICT', 'Parse revision changed')
        prior = db.execute('SELECT * FROM parse_attempts WHERE source_id=? AND input_fingerprint=? ORDER BY rowid DESC LIMIT 1', (sid, key)).fetchone()
        if prior and prior['status'] == 'failed' and not override:
            raise Fault('REPARSE_UNCHANGED_FAILURE', 'Unchanged deterministic parser failure; repair dependency/options or explicitly override')
        token, aid = new_id('lease'), new_id('attempt')
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace('+00:00', 'Z')
        with transaction(db):
            if req['command'] == 'source reparse' and not db.execute('SELECT 1 FROM file_operations WHERE request_id=?', (req['request_id'],)).fetchone():
                self.ledger(db, req, sid, dict(request=req, source_id=sid), 'source_reparse')
            # Exclusive OS workspace gate proves a prior process has exited;
            # fence its token immediately instead of waiting ten minutes.
            db.execute("UPDATE parse_attempts SET status='interrupted' WHERE source_id=? AND status='running'", (sid,))
            db.execute('INSERT INTO parse_attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (aid, sid, req['request_id'], key, dump(config), expected, 'running', None, None, token, expiry, now()))
            db.execute('UPDATE source_state SET latest_attempt_id=? WHERE source_id=?', (aid, sid))
        self.ws.hook('parse_started')
        blocks, limitations, status = parse(raw, config)
        self.ws.hook('parse_finished')
        with transaction(db):
            lease = db.execute('SELECT lease_token,status,lease_expires_at FROM parse_attempts WHERE attempt_id=?', (aid,)).fetchone()
            if lease['lease_token'] != token or lease['status'] != 'running' or lease['lease_expires_at'] <= now():
                raise Fault('REPARSE_IN_PROGRESS', 'Parser execution was fenced')
            current = db.execute('SELECT current_parse_revision FROM source_state WHERE source_id=?', (sid,)).fetchone()[0]
            content_hash = fingerprint(dict(blocks=blocks, limitations=limitations, status=status))
            previous = db.execute('SELECT content_hash FROM source_parses WHERE source_id=? AND parse_revision=?', (sid, current)).fetchone()
            if blocks:
                if previous and previous[0] == content_hash:
                    revision = current
                else:
                    if (current or 0) != expected:
                        raise Fault('VERSION_CONFLICT', 'Readable parse changed during parse')
                    revision = (current or 0) + 1
                    db.execute('INSERT INTO source_parses VALUES(?,?,?,?,?,?,?,?)', (sid, revision, aid, status, dump(limitations), content_hash, dump(config), now()))
                    for block in blocks:
                        db.execute('INSERT INTO source_blocks VALUES(?,?,?,?,?)', (sid, revision, block['block_id'], dump(block['locator']), block['text']))
                    db.execute('UPDATE source_state SET current_parse_revision=? WHERE source_id=?', (revision, sid))
            else:
                revision = current
            db.execute('UPDATE parse_attempts SET status=?,result_revision=?,error_json=? WHERE attempt_id=? AND lease_token=?',
                (status, revision, dump(limitations) if status == 'failed' else None, aid, token))
            data = dict(attempt_id=aid, status=status, parse_revision=revision)
            if req['command'] == 'source import':
                data = self.result(db, sid, False)
            response = success(req, data)
            validate(response, req['command'].replace(' ', '_') + '_response')
            receipt(db, req, response)
            db.execute("UPDATE file_operations SET state='registered',updated_at=? WHERE request_id=?", (now(), req['request_id']))
        self.ws.hook('source_commit')
        return response

    def ledger(self, db, req, sid, desc, kind):
        oid = new_id('op')
        db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (oid, req['request_id'], payload_hash(req), kind, sid, 'staging', dump(desc), '{}', None, None, None, now(), now()))
        return oid

    def write(self, req, held=False):
        with (nullcontext() if held else self.gate(req)), closing(self.ws.db()) as db:
            old = replay(db, req)
            if old:
                return old
            stopped = db.execute("SELECT 1 FROM file_operations WHERE request_id=? AND state='quarantined'", (req['request_id'],)).fetchone()
            if stopped:
                raise Fault('RECOVERY_REQUIRED', 'Source operation was quarantined; do not resume its original request')
            d = req['data']
            if req['command'] == 'source reparse':
                return self.run_parse(db, req, d['source_id'], d['expected_parse_revision'], d['parser_options'], bool(d.get('retry_override')))
            event = db.execute('SELECT source_id FROM source_imports WHERE request_id=?', (req['request_id'],)).fetchone()
            if event:
                state = db.execute('SELECT current_parse_revision FROM source_state WHERE source_id=?', (event[0],)).fetchone()
                return self.run_parse(db, req, event[0], state[0] or 0, {}, True)
            prior = db.execute("SELECT * FROM file_operations WHERE request_id=? AND kind='source_import'", (req['request_id'],)).fetchone()
            if prior:
                desc = load(prior['manifest_json'])
                raw_path = self.ws.paths.managed(self.ws.relative, desc['final'], {'sources'})
                staged = self.ws.paths.managed(self.ws.relative, desc['stage'], {'.staging'})
                if raw_path.exists() or staged.exists():
                    raw = raw_path.read_bytes() if raw_path.exists() else staged.read_bytes()
                else:
                    raw = self.ws.paths.checked(d['path']).read_bytes()
                    if digest(raw) != desc['hash']:
                        raise Fault('FILE_CORRUPT', 'Input changed before recovery')
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    with open(staged, 'xb') as f:
                        f.write(raw); f.flush(); os.fsync(f.fileno())
                if digest(raw) != desc['hash']:
                    raise Fault('FILE_CORRUPT', 'Import recovery bytes differ')
                sid, oid = desc['source_id'], prior['operation_id']
            elif d['kind'] == 'file':
                source = self.ws.paths.checked(d['path'])
                if not source.is_file():
                    raise Fault('FILE_MISSING', 'Input file not found')
                if source.stat().st_size > 20 * 1024 * 1024:
                    raise Fault('INVALID_INPUT', 'Source exceeds 20 MiB')
                raw = source.read_bytes()
                h = digest(raw)
                duplicate = db.execute('SELECT source_id FROM sources WHERE file_hash=?', (h,)).fetchone()
                if duplicate:
                    self.raw(db, duplicate[0])
                    with transaction(db):
                        db.execute('INSERT INTO source_imports VALUES(?,?,?,?,?,?)', (new_id('import'), duplicate[0], req['request_id'], d['title'], source.name, now()))
                        response = success(req, self.result(db, duplicate[0], True))
                        receipt(db, req, response)
                    return response
                sid, oid = new_id('src'), new_id('op')
                suffix = source.suffix.lower()
                desc = dict(request=req, source_id=sid, hash=h,
                    stage=self.ws.relative + '/.staging/' + oid + '/raw' + suffix,
                    final=self.ws.relative + '/sources/' + sid + '/raw' + suffix)
                with transaction(db):
                    db.execute('INSERT INTO file_operations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (oid, req['request_id'], payload_hash(req), 'source_import', sid, 'staging', dump(desc), '{}', None, None, None, now(), now()))
                staged = self.ws.paths.managed(self.ws.relative, desc['stage'], {'.staging'})
                staged.parent.mkdir(parents=True, exist_ok=True)
                with open(staged, 'xb') as f:
                    f.write(raw); f.flush(); os.fsync(f.fileno())
                self.ws.hook('source_staged')
                raw_path = self.ws.paths.managed(self.ws.relative, desc['final'], {'sources'})
            else:
                sid = new_id('src')
            if d['kind'] == 'file':
                raw_path.parent.mkdir(parents=True, exist_ok=True)
                if not raw_path.exists():
                    staged.replace(raw_path)
                self.ws.hook('source_published')
            with transaction(db):
                if d['kind'] != 'file':
                    self.ledger(db, req, sid, dict(request=req, source_id=sid), 'source_import_text')
                db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?)',
                    (sid, 'file' if d['kind'] == 'file' else 'user_text', desc['hash'] if d['kind'] == 'file' else None,
                     desc['final'] if d['kind'] == 'file' else None, d.get('text'), now()))
                db.execute('INSERT INTO source_state VALUES(?,NULL,NULL)', (sid,))
                db.execute('INSERT INTO source_imports VALUES(?,?,?,?,?,?)', (new_id('import'), sid, req['request_id'], d['title'], Path(d['path']).name if d['kind'] == 'file' else None, now()))
            self.ws.hook('source_registered')
            return self.run_parse(db, req, sid, 0, {}, True)

    def inspect(self, oid):
        with closing(self.ws.db(readonly=True)) as db:
            row = db.execute('SELECT * FROM file_operations WHERE operation_id=?', (oid,)).fetchone()
            if not row:
                raise Fault('RESOURCE_NOT_FOUND', 'Operation not found')
            row = dict(row); desc = load(row['manifest_json'])
            if row['kind'] not in ('source_import', 'source_import_text', 'source_reparse') or payload_hash(desc['request']) != row['payload_hash']:
                raise Fault('FILE_CORRUPT', 'Source operation descriptor mismatch')
            files = []
            for key, role in (('stage', '.staging'), ('final', 'sources')):
                if key in desc:
                    p = self.ws.paths.managed(self.ws.relative, desc[key], {role})
                    if p.is_file():
                        raw = p.read_bytes(); files.append(dict(path=desc[key], sha256=digest(raw), bytes=len(raw)))
            active = row['state'] not in ('registered', 'quarantined')
            return dict(operation_id=oid, original_request_id=row['request_id'], kind=row['kind'], state=row['state'],
                expected_state_hash=fingerprint(dict(row=row, files=files)), recoverable=active,
                actions=['resume', 'quarantine'] if active else [], files=files, limitations=[])

    def recover(self, req):
        with self.ws.gate(), closing(self.ws.db()) as db:
            old = replay(db, req)
            if old:
                return old
            d = req['data']; info = self.inspect(d['operation_id'])
            if req['request_id'] == info['original_request_id']:
                raise Fault('REQUEST_ID_REUSED', 'Recovery requires a new request ID')
            if info['expected_state_hash'] != d['expected_state_hash']:
                raise Fault('VERSION_CONFLICT', 'Source recovery state changed')
            if d['action'] not in info['actions']:
                raise Fault('INVALID_INPUT', 'Unsupported source recovery action')
            row = db.execute('SELECT * FROM file_operations WHERE operation_id=?', (d['operation_id'],)).fetchone()
            original = load(row['manifest_json'])['request']
            if d['action'] == 'resume':
                self.write(original, held=True)
            else:
                with transaction(db):
                    db.execute("UPDATE file_operations SET state='quarantined',updated_at=? WHERE operation_id=?", (now(), d['operation_id']))
            # Same wire result as backup recovery.
            data = self.inspect(d['operation_id'])
            response = success(req, data)
            validate(response, 'operation_recover_response')
            with transaction(db):
                receipt(db, req, response)
            return response

    def read(self, req):
        d = req['data']
        with closing(self.ws.db(readonly=True)) as db:
            db.execute('BEGIN')
            if req['command'] == 'source read':
                self.raw(db, d['source_id'])
                rev = d.get('parse_revision') or db.execute('SELECT current_parse_revision FROM source_state WHERE source_id=?', (d['source_id'],)).fetchone()[0]
                if not rev:
                    raise Fault('NO_READABLE_PARSE', 'Source has no readable parse')
                parsed = db.execute('SELECT * FROM source_parses WHERE source_id=? AND parse_revision=?', (d['source_id'], rev)).fetchone()
                if not parsed:
                    raise Fault('VERSION_NOT_FOUND', 'Parse version not found')
                rows = db.execute('SELECT * FROM source_blocks WHERE source_id=? AND parse_revision=? ORDER BY rowid', (d['source_id'], rev)).fetchall()
            else:
                rows = db.execute('SELECT b.* FROM source_blocks b JOIN source_state s ON b.source_id=s.source_id AND b.parse_revision=s.current_parse_revision ORDER BY b.source_id,b.rowid').fetchall()
                if d.get('source_ids'):
                    for sid in d['source_ids']:
                        self.raw(db, sid)
                    rows = [r for r in rows if r['source_id'] in d['source_ids']]
                for sid in {r['source_id'] for r in rows}:
                    self.raw(db, sid)
            items = [dict(source_id=r['source_id'], parse_revision=r['parse_revision'], block_id=r['block_id'], locator=load(r['locator_json']), text=r['text']) for r in rows]
            if d.get('block_ids'):
                if not set(d['block_ids']) <= {b['block_id'] for b in items}:
                    raise Fault('REFERENCE_MISMATCH', 'Requested block missing')
                items = [b for b in items if b['block_id'] in d['block_ids']]
            if 'keywords' in d:
                items = [b for b in items if (any if d['match_mode'] == 'any' else all)(norm(t) in norm(b['text']) for t in d['keywords'])]
            result = page(items, d, fingerprint(items))
            if req['command'] == 'source read':
                result.update(source_id=d['source_id'], parse_revision=rev, limitations=load(parsed['limitations_json']))
                result['latest_attempt_status'] = self.result(db, d['source_id'], False)['latest_attempt_status']
            return success(req, result)
