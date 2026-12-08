"""Root/role checks, no links, and cooperative process locks."""
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

from .protocol import Fault


class ManagedPath(type(Path())):
    """Keep normal paths in manifests, use Windows extended paths for OS calls.

    Only constructed AFTER root/role/link validation. This does not change the
    accepted wire syntax or allow callers to supply device paths.
    """
    def __fspath__(self):
        text = str(self)
        if os.name == "nt" and os.path.isabs(text) and not text.startswith("\\\\?\\"):
            return "\\\\?\\" + text
        return text

    def iterdir(self):
        # Python 3.14's Path.iterdir uses str(self), bypassing __fspath__.
        with os.scandir(os.fspath(self)) as entries:
            names = [entry.name for entry in entries]
        return iter(self / name for name in names)


def lexical(text):
    if not isinstance(text, str) or not text or "\\" in text:
        raise Fault("PATH_OUTSIDE_ROOT", "Use nonempty root-relative forward-slash paths")
    parts = text.split("/")
    for p in parts:
        if (p in ("", ".", "..") or p[-1:] in (" ", ".") or
                re.search(r'[\x00-\x1f<>:"|?*]', p) or
                re.match(r"^(con|prn|aux|nul|com[1-9鹿虏鲁]|lpt[1-9鹿虏鲁])(?:\.|$)", p, re.I)):
            raise Fault("PATH_OUTSIDE_ROOT", "Unsafe or ambiguous path")
    return parts


def output_parent(ws):
    return '简历成品' if ws.relative == '.data/workspace' else ws.relative + '/简历成品'


def source_members(ws, root, main):
    """Exclude published PDF and local engine outputs only in a user-facing resume folder."""
    excluded = set()
    if root.startswith(output_parent(ws) + '/'):
        stem = main.removesuffix('.tex')
        excluded = {stem + ext for ext in ('.aux', '.out', '.log', '.pdf', '.synctex.gz')}
        excluded.add('resume.pdf')
    folder = ws.paths.checked(root)
    for path in ws.paths.walk(root):
        if path.is_file() and path.relative_to(folder).as_posix() not in excluded:
            yield path


class Paths:
    def __init__(self, root):
        # A caller may name the root through a junction or a platform alias.
        # Pin its physical location once; managed descendants still reject links.
        self.root = Path(root).resolve()

    def checked(self, relative):
        parts = lexical(relative)
        current = ManagedPath(self.root)
        for part in parts:
            if current.exists():
                matches = [p.name for p in current.iterdir() if p.name.casefold() == part.casefold()]
                if matches and matches != [part]:
                    raise Fault("PATH_OUTSIDE_ROOT", "Case-equivalent path is ambiguous")
            current = current / part
            try:
                s = current.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
                raise Fault("PATH_OUTSIDE_ROOT", "Links and reparse points are not managed paths")
            if stat.S_ISREG(s.st_mode) and s.st_nlink > 1:
                raise Fault("PATH_OUTSIDE_ROOT", "Hard-linked files are not managed paths")
        # resolve() may expose the native extended prefix; compare normalized
        # logical paths after rejecting every reparse point along the route.
        resolved = str(current.resolve())
        if os.name == "nt" and resolved.startswith("\\\\?\\"):
            resolved = resolved[4:]
        if not Path(resolved).is_relative_to(self.root):
            raise Fault("PATH_OUTSIDE_ROOT", "Resolved path escapes project")
        return current

    def workspace(self, relative):
        parts = lexical(relative)
        allowed = relative == ".data/workspace" or (parts[:2] == [".data", "stage-tests"] and len(parts) >= 4)
        if not allowed:
            raise Fault("PATH_ROLE_MISMATCH", "Workspace must be .data/workspace or an isolated .data/stage-tests run")
        return self.checked(relative)

    def walk(self, relative):
        directory = self.checked(relative)
        for child in directory.iterdir():
            rel = child.relative_to(self.root).as_posix()
            safe = self.checked(rel)
            yield safe
            if safe.is_dir():
                yield from self.walk(rel)

    def managed(self, workspace, relative, roles):
        prefix = lexical(workspace)
        parts = lexical(relative)
        if parts[:len(prefix)] != prefix or len(parts) <= len(prefix) or parts[len(prefix)] not in roles:
            raise Fault("PATH_ROLE_MISMATCH", "Path has wrong workspace or directory role")
        return self.checked(relative)


@contextmanager
def lock(paths, relative):
    path = paths.checked(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    paths.checked(relative)
    with open(path, "a+b") as f:
        if f.seek(0, os.SEEK_END) == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Fault("DB_BUSY", "Workspace maintenance gate is busy") from exc
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
