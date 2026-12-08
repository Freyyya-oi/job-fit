"""Immutable resource objects and self-describing compact source archives.

Logical manifests stay complete. Work and exports remain ordinary files. No
links, global cache, automatic migration or resource garbage collection is used.
"""
import os
import re
from uuid import uuid4

from .protocol import Fault, canonical, digest, fingerprint, strict_load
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


def atomic(ws, relative, raw):
    p = ws.paths.checked(relative)
    if p.exists():
        if p.read_bytes() != raw:
            raise Fault('FILE_CORRUPT', 'Immutable member changed: ' + relative)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    temp = ws.path('.staging/resource-' + uuid4().hex + '.tmp')
    temp.parent.mkdir(parents=True,exist_ok=True)
    with open(temp, 'xb') as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    ws.paths.checked(relative)
    os.replace(temp, p)


def put_blob(ws, raw):
    sha256 = digest(raw)
    relative = blob_path(ws.relative, sha256)
    atomic(ws, relative, raw)
    return sha256


def write_archive(ws, manifest, files):
    if set(files) != {f['path'] for f in manifest['files']}:
        raise Fault('FILE_CORRUPT', 'Archive input membership differs')
    pooled = {}
    for f in manifest['files']:
        raw = files[f['path']]
        if (len(raw), digest(raw)) != (f['bytes'], f['sha256']):
            raise Fault('FILE_CORRUPT', 'Archive input differs')
        if f['role'] in ROLES:
            pooled[f['path']] = put_blob(ws, raw)
        else:
            atomic(ws, manifest['project_root'] + '/' + f['path'], raw)
    marker = dict(version=1, files_hash=fingerprint(manifest['files']), resources=pooled)
    atomic(ws, manifest['project_root'] + '/' + MARKER, canonical(marker))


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


def discard_archive(ws, manifest):
    """Idempotently release a registered operation's known private preimage.

    Never delete pooled objects. Unknown/edited bytes stop cleanup. This works
    after interruption between individual unlinks and never recursively deletes.
    """
    root = manifest['project_root']
    folder = ws.paths.checked(root)
    if not folder.exists(): return
    pooled = read_map(ws, manifest)
    expected = {root + '/' + f['path']: f['sha256'] for f in manifest['files'] if pooled is None or f['path'] not in pooled}
    marker = root + '/' + MARKER
    if pooled is not None: expected[marker] = digest(ws.paths.checked(marker).read_bytes())
    actual = {p.relative_to(ws.paths.root).as_posix() for p in ws.paths.walk(root) if p.is_file()}
    if not actual <= expected.keys(): raise Fault('SOURCE_CHANGED', 'Unknown cleanup member preserved')
    for relative in sorted(actual, key=lambda p: (p == marker, p)):
        p = ws.paths.checked(relative)
        if digest(p.read_bytes()) != expected[relative]: raise Fault('SOURCE_CHANGED', 'Edited cleanup member preserved')
    for relative in sorted(actual, key=lambda p: (p == marker, p)):
        p = ws.paths.checked(relative)
        if digest(p.read_bytes()) != expected[relative]: raise Fault('SOURCE_CHANGED', 'Concurrent cleanup edit preserved')
        p.unlink(); ws.hook('resource_cleanup_member')
    for p in sorted((p for p in ws.paths.walk(root) if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        p.rmdir()
    folder.rmdir()


def release_build(ws, saved):
    """Retain exact input manifest and diagnostics; release only known resources."""
    m = saved.get('input_manifest')
    if not m: return  # Existing builds are not migrated or cleaned implicitly.
    root = saved['root']
    removed = []
    for f in m['files']:
        if f['role'] not in ROLES: continue
        relative = root + '/' + f['path']
        p = ws.paths.checked(relative)
        if p.exists():
            raw = p.read_bytes()
            if (len(raw), digest(raw)) != (f['bytes'], f['sha256']):
                raise Fault('SOURCE_CHANGED', 'Changed build resource preserved')
            put_blob(ws, raw)
        else:
            blob = ws.paths.checked(blob_path(ws.relative, f['sha256']))
            if not blob.is_file() or digest(blob.read_bytes()) != f['sha256']:
                raise Fault('FILE_MISSING', 'Cannot release unpreserved build resource')
        removed.append(f)
    # This durable record is written before deletion; it pins exact resources
    # for trial and failed builds as well as regular successful builds.
    record = dict(version=1, input_manifest=m, resources=removed)
    atomic(ws, root + '/resources-retained.json', canonical(record))
    for f in removed:
        p = ws.paths.checked(root + '/' + f['path'])
        if p.exists():
            if digest(p.read_bytes()) != f['sha256']: raise Fault('SOURCE_CHANGED', 'Concurrent build edit preserved')
            p.unlink(); ws.hook('build_resource_released')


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
