"""Read-only compatibility for historical archives and backup inventories.

Logical manifests stay complete. Work and exports remain ordinary files. No
links, global cache, automatic migration or resource garbage collection is used.
"""
import re

from .protocol import Fault, digest, fingerprint, strict_load
from .paths import lexical, source_members

MARKER = '.jobfit-resources.json'
ROLES = {'font', 'image'}


def blob_path(workspace, sha256):
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', sha256):
        raise Fault('FILE_CORRUPT', 'Invalid resource hash')
    token = sha256[7:]
    return workspace + '/resources/sha256/' + token[:2] + '/' + token


def mapping(manifest, saved):
    """Validate internal references without consulting another workspace."""
    entries = {f['path']: f for f in manifest['files']}
    if len(entries) != len(manifest['files']) or MARKER in entries:
        raise Fault('FILE_CORRUPT', 'Duplicate or reserved archive member')
    if (not isinstance(saved, dict) or set(saved) != {'version', 'files_hash', 'resources'} or
            saved['version'] != 1 or saved['files_hash'] != fingerprint(manifest['files']) or
            not isinstance(saved['resources'], dict)):
        raise Fault('FILE_CORRUPT', 'Resource map differs from source manifest')
    for name, sha256 in saved['resources'].items():
        f = entries.get(name)
        if not f or f['role'] not in ROLES or f['sha256'] != sha256:
            raise Fault('FILE_CORRUPT', 'Resource reference differs from source manifest')
        blob_path('workspace', sha256)
    return saved['resources']


def read_map(ws, manifest):
    p = ws.paths.checked(manifest['project_root'] + '/' + MARKER)
    return mapping(manifest, strict_load(p.read_bytes())) if p.is_file() else None


def members(ws, manifest):
    """Validate a new compact archive or a legacy full directory."""
    expected_hash = fingerprint({k: manifest[k] for k in ('manifest_version', 'main_file', 'files', 'environment_requirements')})
    if manifest['hash'] != expected_hash:
        raise Fault('FILE_CORRUPT', 'Source manifest hash differs')
    pooled = read_map(ws, manifest)
    root = manifest['project_root']
    physical, files, local = set(), {}, set()
    for f in manifest['files']:
        name = f['path']
        lexical(name)
        relative = blob_path(ws.relative, pooled[name]) if pooled is not None and name in pooled else root + '/' + name
        if pooled is None or name not in pooled: local.add(relative)
        p = ws.paths.checked(relative)
        if not p.is_file(): raise Fault('FILE_MISSING', 'Source resource missing: ' + relative)
        raw = p.read_bytes()
        if (len(raw), digest(raw)) != (f['bytes'], f['sha256']):
            raise Fault('FILE_CORRUPT', 'Source resource changed: ' + relative)
        files[name] = raw; physical.add(relative)
    if pooled is not None:
        local.add(root + '/' + MARKER); physical.add(root + '/' + MARKER)
    actual = {p.relative_to(ws.paths.root).as_posix() for p in source_members(ws, root, manifest['main_file'])}
    if actual != local:
        raise Fault('FILE_CORRUPT', 'Archive membership differs')
    return physical, files


def capture_member(desc, index, original):
    prefix = desc['capture']['database_member'].removesuffix('/database/jobfit.sqlite')
    layout = desc['capture'].get('member_layout')
    if layout == 'sha256':
        token = original['sha256'][7:]
        blob_path('workspace', original['sha256'])
        name = token[:2] + '/' + token
    elif layout == 'indexed': name = str(index)
    elif layout is None: name = original['path']
    else: raise Fault('FILE_CORRUPT', 'Unknown backup member layout')
    return prefix + '/files/' + name


def template_members(ws, manifest):
    ws.paths.managed(ws.relative, manifest['project_root'], {'templates'})
    return members(ws, manifest)[0]


def current_files(ws, record):
    root = record['work_root']
    return {p.relative_to(ws.paths.root).as_posix() for p in source_members(ws, root, record['main_file'])}


def live_delivery(value):
    return any(f['path'].endswith('/builds/current/resume.pdf') or
               ('简历成品' in f['path'].split('/') and f['path'].endswith('/resume.pdf'))
               for f in value['files'])


def current_export(db, value):
    row = db.execute('SELECT d.delivery_id,d.revision,h.revision FROM deliveries d JOIN resume_heads h USING(resume_id) WHERE d.resume_id=? ORDER BY d.rowid DESC LIMIT 1', (value['resume_id'],)).fetchone()
    return row and row[0] == value['delivery_id'] and row[1] == row[2]
