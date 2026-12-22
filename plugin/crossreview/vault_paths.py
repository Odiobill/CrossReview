"""Pinned vault roots and bounded, descriptor-relative reads."""

from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import stat
import secrets
from threading import Event
import struct

from .contracts import Blocked
from .repository import git, git_identity


@dataclass(frozen=True)
class Root:
    path: Path
    key: str
    identity: str


_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def _identity(path: Path, fd: int) -> str:
    """Bind the opened directory to its creation time, even on inode reuse."""
    # Linux UAPI struct statx is 256 bytes. stx_mask starts at 0 and
    # stx_btime (signed seconds and unsigned nanoseconds) at 0x50.
    statx = getattr(ctypes.CDLL(None), 'statx', None)
    data = ctypes.create_string_buffer(256)
    empty_path, birth_time = 0x1000, 0x800
    if (statx is None or statx(fd, b'', empty_path, birth_time, data) != 0
            or not struct.unpack_from('=I', data)[0] & birth_time):
        raise Blocked('unsafe-vault-path')
    seconds, nanos = struct.unpack_from('=qI', data, 0x50)
    info = os.fstat(fd)
    stamp = f'{info.st_dev}:{info.st_ino}:{seconds}:{nanos}'
    return hashlib.sha256(os.fsencode(str(path)) + b'\0' + stamp.encode()).hexdigest()


def _canonical(path: Path) -> None:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise Blocked('unsafe-vault-path')


def directory_id(path: Path) -> str:
    try:
        _canonical(path)
        fd = os.open(path, _DIRECTORY)
        try:
            return _identity(path, fd)
        finally:
            os.close(fd)
    except (OSError, ValueError, RuntimeError) as exc:
        raise Blocked('unsafe-vault-path') from exc


def _checkout_key(path: Path) -> str:
    marker = path / '.git'
    info = marker.lstat()
    root, key = git_identity(path)
    if root != path:
        raise Blocked('unsafe-vault-path')
    directory = Path(os.fsdecode(git(path, 'rev-parse', '--absolute-git-dir').removesuffix(b'\n')))
    common = Path(os.fsdecode(git(path, 'rev-parse', '--path-format=absolute',
                                    '--git-common-dir').removesuffix(b'\n')))
    if stat.S_ISDIR(info.st_mode) and directory == common == marker:
        return key
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Blocked('unsafe-vault-path')
    # Git accepts arbitrary gitfiles, even when they point at another worktree's
    # metadata. Require the registered path and the administrative backlink.
    raw = git(path, 'worktree', 'list', '--porcelain', '-z')
    record = b'worktree ' + os.fsencode(path)
    registered = any(fields[0] == record and b'bare' not in fields and
                     not any(field.startswith(b'prunable') for field in fields)
                     for fields in (entry.split(b'\0') for entry in raw.split(b'\0\0')))
    if not registered:
        raise Blocked('unsafe-vault-path')
    if directory == common:
        if raw.split(b'\0', 1)[0] != record:
            raise Blocked('unsafe-vault-path')
    else:
        backlink = Path(os.fsdecode((directory / 'gitdir').read_bytes().removesuffix(b'\n')))
        if not backlink.is_absolute():
            backlink = directory / backlink
        if backlink.resolve(strict=True) != marker:
            raise Blocked('unsafe-vault-path')
    return key


def identify(path: Path, primary: Path) -> Root:
    try:
        identity = directory_id(path)
        key = _checkout_key(path)
        source = primary.resolve(strict=True)
        try:
            source, source_key = git_identity(source)
        except Blocked:
            source_key = None
        if (key == source_key or path.is_relative_to(source) or
                source.is_relative_to(path) or identity != directory_id(path)):
            raise Blocked('unsafe-vault-path')
        return Root(path, key, identity)
    except (OSError, ValueError, RuntimeError) as exc:
        raise Blocked('unsafe-vault-path') from exc


def _parts(relative: str) -> list[str]:
    parts = relative.split('/')
    if '\\' in relative or '\0' in relative or any(not p or p.startswith('.') for p in parts):
        raise Blocked('unsafe-vault-path')
    return parts


def _verify_root(root: Root) -> None:
    if directory_id(root.path) != root.identity or _checkout_key(root.path) != root.key:
        raise Blocked('unsafe-vault-path')


def _nested(fd: int) -> None:
    try:
        os.stat('.git', dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise Blocked('unsafe-vault-path')


@contextmanager
def _parent(root: Root, parts: list[str]):
    with ExitStack() as stack:
        _verify_root(root)
        fd = os.open('/', _DIRECTORY)
        stack.callback(os.close, fd)
        for part in root.path.parts[1:]:
            fd = os.open(part, _DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
        if _identity(root.path, fd) != root.identity:
            raise Blocked('unsafe-vault-path')
        parent = root.path
        for part in parts[:-1]:
            fd = os.open(part, _DIRECTORY, dir_fd=fd)
            stack.callback(os.close, fd)
            parent /= part
            _nested(fd)
        yield fd, parent


def _leaf(fd: int, name: str) -> os.stat_result | None:
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(info.st_mode):
        child = os.open(name, _DIRECTORY, dir_fd=fd)
        try:
            _nested(child)
        finally:
            os.close(child)
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Blocked('unsafe-vault-path')
    return info


def checked(root: Root, relative: str) -> Path:
    try:
        parts = _parts(relative)
        with _parent(root, parts) as (fd, _):
            _leaf(fd, parts[-1])
        return root.path.joinpath(*parts)
    except (OSError, ValueError, RuntimeError) as exc:
        raise Blocked('unsafe-vault-path') from exc


def _load_at(fd: int, name: str, *, max_bytes: int | None = None) -> tuple[bytes, os.stat_result]:
    """Read an already pinned parent's regular leaf without reopening its root."""
    _parts(name)
    if '/' in name:
        raise Blocked('unsafe-vault-path')
    _nested(fd)
    limit = (512 if name == 'index.md' else 128) * 1024
    if max_bytes is not None:
        limit = min(limit, max_bytes)
    expected = _leaf(fd, name)
    if expected is None or not stat.S_ISREG(expected.st_mode) or expected.st_size > limit:
        raise Blocked('unsafe-vault-path')
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(handle, 'rb', buffering=0) as stream:
        actual = os.fstat(handle)
        if actual != expected or actual.st_nlink != 1:
            raise Blocked('unsafe-vault-path')
        content = stream.read(actual.st_size)
        after = os.fstat(handle)
        if (len(content) != actual.st_size or after.st_mtime_ns != actual.st_mtime_ns or
                after.st_ctime_ns != actual.st_ctime_ns or after.st_size != actual.st_size or after.st_nlink != 1):
            raise Blocked('unsafe-vault-path')
    _nested(fd)
    if _leaf(fd, name) != after:
        raise Blocked('unsafe-vault-path')
    return content, after


def load(root: Root, relative: str, parent_id: str, *, max_bytes: int | None = None) -> bytes:
    try:
        path = checked(root, relative)
        parts = _parts(relative)
        with _parent(root, parts) as (fd, parent):
            if _identity(parent, fd) != parent_id:
                raise Blocked('unsafe-vault-path')
            content, after = _load_at(fd, parts[-1], max_bytes=max_bytes)
            checked(root, relative)
            if directory_id(parent) != parent_id or path.lstat() != after:
                raise Blocked('unsafe-vault-path')
            return content
    except (OSError, ValueError, RuntimeError) as exc:
        raise Blocked('unsafe-vault-path') from exc


def publish(root: Root, relative: str, data: bytes, expected: str,
            parent_id: str, cancel: Event | None = None) -> None:
    """Publish bounded bytes in a pinned directory using optimistic concurrency."""
    parts = _parts(relative)
    name = parts[-1]
    if len(data) > (512 if name == 'index.md' else 128) * 1024:
        raise Blocked('unsafe-vault-path')

    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise Blocked('cancelled')

    def verify(fd, parent):
        check_cancel()
        if _identity(parent, fd) != parent_id or directory_id(parent) != parent_id:
            raise Blocked('collection_changed')
        _verify_root(root)
        _nested(fd)
        if expected == 'absent':
            if _leaf(fd, name) is not None:
                raise Blocked('conflict')
        else:
            if _leaf(fd, name) is None:
                raise Blocked('conflict')
            raw, _ = _load_at(fd, name)
            if hashlib.sha256(raw).hexdigest() != expected:
                raise Blocked('conflict')

    try:
        with _parent(root, parts) as (fd, parent):
            verify(fd, parent)
            temporary = '.crossreview-' + secrets.token_hex(16)
            handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                             os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(handle, 'wb') as stream:
                    owned = os.fstat(stream.fileno())
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                    verify(fd, parent)
                    if not os.path.samestat(owned, os.stat(temporary, dir_fd=fd, follow_symlinks=False)):
                        raise Blocked('conflict')
                    check_cancel()
                    if expected == 'absent':
                        library = ctypes.CDLL(None, use_errno=True)
                        rename = getattr(library, 'renameat2', None)
                        if rename is None:
                            raise Blocked('unsafe-vault-path')
                        if rename(fd, os.fsencode(temporary), fd, os.fsencode(name), 1):
                            error = ctypes.get_errno()
                            if error == errno.EEXIST:
                                raise Blocked('conflict')
                            raise OSError(error, os.strerror(error))
                    else:
                        os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                    os.fsync(fd)
            finally:
                with suppress(FileNotFoundError):
                    if os.path.samestat(owned, os.stat(temporary, dir_fd=fd, follow_symlinks=False)):
                        os.unlink(temporary, dir_fd=fd)
    except FileExistsError as exc:
        raise Blocked('conflict') from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise Blocked('unsafe-vault-path') from exc
