"""Freeze explicitly selected Git and worktree material before disclosure."""

from contextlib import contextmanager
from dataclasses import dataclass
import difflib
import hashlib
import json
import os
from pathlib import PurePosixPath
import re
import stat

from .contracts import Assignment, Blocked, read_fields
from .repository import Repo, git, resolve


MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 10000
REQUIRED = {
    'task': {'brief', 'constraints', 'report', 'cumulative_review'},
    'fix': {'fix_report'},
    'branch': {'plan', 'spec', 'prior_resolutions', 'deferred_findings'},
    'document': {'document', 'constraints', 'rubric'},
}


@dataclass(frozen=True)
class Snapshot:
    repo: Repo
    job: Assignment
    base: str | None
    head: str
    files: dict[str, bytes]
    artifacts: dict[str, bytes]
    before: dict[str, bytes]
    diff: bytes
    commits: tuple[str, ...]
    commit_metadata: bytes
    fingerprint: str
    modes: dict[str, str]
    before_modes: dict[str, str]
    tracked: frozenset[str]
    binary_paths: frozenset[str]


def _path(name: str) -> tuple[str, ...]:
    path = PurePosixPath(name)
    if (path.is_absolute() or not path.parts or str(path) != name or
            any(part == '..' or part.lower() == '.git' for part in path.parts) or
            '\\' in name or '\0' in name):
        raise Blocked('invalid_path')
    return path.parts


@contextmanager
def _parent(repo: Repo, name: str):
    parts = _path(name)
    directory = os.open(repo.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
            try:
                os.stat('.git', dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise Blocked('nested_repository')
        yield directory, parts[-1]
    finally:
        os.close(directory)


def _read(repo: Repo, name: str, missing: bool = False, *,
          limit: int | None = None) -> tuple[bytes, str] | None:
    limit = MAX_BYTES if limit is None else limit
    try:
        with _parent(repo, name) as (directory, leaf):
            descriptor = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                    raise Blocked('unsupported_file')
                contents = stream.read(limit + 1)
                if len(contents) > limit:
                    raise Blocked('snapshot_too_large')
                return contents, '100755' if info.st_mode & stat.S_IXUSR else '100644'
    except FileNotFoundError as exc:
        if missing:
            return None
        raise Blocked('missing_material') from exc
    except OSError as exc:
        raise Blocked('unsupported_file') from exc


def _revision(repo: Repo, ref: str) -> str:
    return git(repo.root, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode('ascii').strip()


def _tree(repo: Repo, revision: str, *, inventory_limit: int | None = None) -> dict[str, tuple[str, str]]:
    result = {}
    options = {} if inventory_limit is None else dict(inventory_limit=inventory_limit)
    for record in git(repo.root, 'ls-tree', '-r', '-z', revision, **options).split(b'\0'):
        if record:
            metadata, name = record.split(b'\t', 1)
            mode, _, oid = metadata.decode('ascii').split()
            result[os.fsdecode(name)] = (mode, oid)
    return result


def _blob(repo: Repo, tree: dict[str, tuple[str, str]], name: str) -> tuple[bytes, str] | None:
    _path(name)
    if name not in tree:
        if any('/'.join(name.split('/')[:index]) in tree for index in range(1, len(name.split('/')))):
            raise Blocked('unsupported_file')
        return None
    mode, oid = tree[name]
    if mode not in ('100644', '100755'):
        raise Blocked('unsupported_file')
    if int(git(repo.root, 'cat-file', '-s', oid)) > MAX_BYTES:
        raise Blocked('snapshot_too_large')
    return git(repo.root, 'cat-file', 'blob', oid), mode


# Git may change the ls-files --debug layout. Reject unfamiliar layouts
# instead of losing paths. Only NUL delimits the end of each name.
_INDEX_ENTRY = re.compile(
    rb'([HhSs]) ([0-7]{6}) ([0-9a-f]{40}(?:[0-9a-f]{24})?) 0\t([^\0]+)\0'
    rb'  ctime: (\d+):(\d+)\n  mtime: (\d+):(\d+)\n'
    rb'  dev: \d+\tino: \d+\n  uid: \d+\tgid: \d+\n  size: (\d+)\tflags: ([0-9a-f]+)\n')


def _index(repo: Repo, *, inventory_limit: int | None = None):
    options = {} if inventory_limit is None else dict(inventory_limit=inventory_limit)
    listing = git(repo.root, 'ls-files', '-v', '--stage', '--debug', '-z', **options)
    offset = 0
    while offset < len(listing):
        entry = _INDEX_ENTRY.match(listing, offset)
        if not entry:
            raise Blocked('unsupported_index')
        flag, mode, oid, path, cs, cn, ms, mn, size, flags = entry.groups()
        times = int(cs) * 10**9 + int(cn), int(ms) * 10**9 + int(mn), int(size)
        yield os.fsdecode(path), (mode.decode(), oid.decode()), flag.upper() == b'S', times, int(flags, 16)
        offset = entry.end()


def _matches_blob(repo: Repo, name: str, expected: tuple[str, str]) -> bool:
    """Compare raw stat-dirty bytes without running Git filters or staging a file."""
    mode, oid = expected
    digest = hashlib.sha256() if len(oid) == 64 else hashlib.sha1(usedforsecurity=False)
    with _parent(repo, name) as (directory, leaf):
        info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode) and mode == '120000':
            target = os.readlink(os.fsencode(leaf), dir_fd=directory)
            digest.update(f'blob {len(target)}\0'.encode() + target)
        elif stat.S_ISREG(info.st_mode) and mode == ('100755' if info.st_mode & stat.S_IXUSR else '100644'):
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise Blocked('unsupported_file')
                digest.update(f'blob {info.st_size}\0'.encode())
                remaining = info.st_size
                while remaining:
                    chunk = stream.read(min(65536, remaining))
                    if not chunk:
                        return False
                    digest.update(chunk)
                    remaining -= len(chunk)
                if stream.read(1):
                    return False
        else:
            return False
    return digest.hexdigest() == oid


def _working(repo: Repo, prior: dict[str, tuple[str, str]]):
    # A working-tree Git diff can execute configured clean/process filters
    # before consent. Compare cached stat information and raw candidates instead.
    tracked, sparse, changed = set(), {}, set()
    for name, indexed, skip, cached, _ in _index(repo):
        tracked.add(name)
        old = prior.get(name)
        try:
            info = (repo.root / name).lstat()
        except FileNotFoundError:
            if skip:
                sparse[name] = indexed
            if old != sparse.get(name):
                changed.add(name)
            continue
        if indexed[0] == '160000' and stat.S_ISDIR(info.st_mode):
            # A checkout inside an initialized submodule can move HEAD without
            # touching the superproject's index or the directory's timestamps.
            module = repo.root / name
            try:
                (module / '.git').lstat()
            except FileNotFoundError:
                head = indexed[1]  # Uninitialized submodule.
            else:
                head = git(module, 'rev-parse', '--verify', 'HEAD^{commit}').decode('ascii').strip()
            if old != indexed or head != indexed[1]:
                raise Blocked('unsupported_file')
            continue
        if old == indexed and cached == (info.st_ctime_ns, info.st_mtime_ns, info.st_size):
            continue
        if old is None or not _matches_blob(repo, name, old):
            changed.add(name)
    return tracked, sparse, changed | (prior.keys() - tracked)


def freeze(repo: Repo, job: Assignment) -> Snapshot:
    if resolve(repo.root, repo.worktree_id) != repo or job.worktree_id not in (None, repo.worktree_id):
        raise Blocked('repository_changed')
    roles = dict(job.artifacts)
    if job.origin == 'workflow' and not REQUIRED.get(job.kind, set()) <= roles.keys():
        raise Blocked('missing_material')
    if job.kind == 'fix' and not job.selected_ids:
        raise Blocked('missing_findings')
    if job.kind in ('task', 'fix', 'branch') and (not job.base or not job.head or job.target_mode != 'committed'):
        raise Blocked('missing_material')
    head = _revision(repo, job.head) if job.head else repo.head
    base = _revision(repo, job.base) if job.base else None
    if job.target_mode == 'working' and (not base or head != repo.head):
        raise Blocked('missing_material')
    if job.kind == 'branch':
        bases = git(repo.root, 'merge-base', '--all', base, head).decode('ascii').split()
        if len(bases) != 1:
            raise Blocked('ambiguous_base')
        base = bases[0]
    if base:
        git(repo.root, 'merge-base', '--is-ancestor', base, head)
    prior = _tree(repo, base) if base and job.target_mode != 'draft' else {}
    context = set(job.context_paths)
    untracked = set(job.untracked_paths)
    changed = set()
    if job.target_mode == 'working':
        try:
            tracked, sparse, changed = _working(repo, prior)
        except OSError as exc:
            raise Blocked('unsupported_file') from exc
        changed |= untracked
        if untracked & tracked or context - tracked - untracked:
            raise Blocked('invalid_scope')
    else:
        if untracked:
            raise Blocked('invalid_scope')
        current = _tree(repo, head)
        tracked = set(current)
        if job.target_mode == 'committed' and base:
            changed = {name for name in prior.keys() | current.keys() if prior.get(name) != current.get(name)}
    artifacts = set(job.artifact_paths) | set(roles.values())
    if job.target_mode == 'draft':
        artifacts |= context
        context = set()
        if not artifacts:
            raise Blocked('missing_material')
    if len(changed | context | artifacts) > MAX_FILES:
        raise Blocked('snapshot_too_large')
    files, before, material, modes, before_modes = {}, {}, {}, {}, {}
    diff = bytearray()
    binaries = set()
    total = 0
    for name in sorted(changed | context | artifacts):
        old = _blob(repo, prior, name) if name in changed else None
        if name in artifacts:
            artifact = _read(repo, name)
            material[name] = artifact[0]
            total += len(artifact[0])
        new = None
        if job.target_mode == 'working':
            if name in sparse:
                new = _blob(repo, sparse, name)
            elif name in tracked or name in untracked:
                new = _read(repo, name, missing=name not in context and name not in untracked)
        elif name in changed or name in context:
            new = _blob(repo, current, name)
        if name in context and new is None:
            raise Blocked('missing_material')
        if name in changed and old != new:
            if old:
                before[name], before_modes[name] = old
            # Keep raw bytes in the snapshot for drift checks, outside the review diff.
            if any(item and b'\0' in item[0][:8000] for item in (old, new)):
                binaries.add(name)
            elif job.target_mode == 'working':
                diff.extend(os.fsencode(f'diff {name}\n'))
                diff.extend(f"mode {old[1] if old else '-'} -> {new[1] if new else '-'}\n".encode())
                old_bytes = old[0] if old else b''
                new_bytes = new[0] if new else b''
                if b'\0' in old_bytes or b'\0' in new_bytes:
                    diff.extend(b'Binary content changed (see frozen preimage and file)\n')
                else:
                    patch = difflib.diff_bytes(difflib.unified_diff,
                                               old_bytes.splitlines(keepends=True),
                                               new_bytes.splitlines(keepends=True),
                                               os.fsencode('a/' + name), os.fsencode('b/' + name))
                    for line in patch:
                        diff.extend(line)
                        if not line.endswith(b'\n'):
                            diff.extend(b'\n\\ No newline at end of file\n')
                        if total + len(diff) > MAX_BYTES:
                            raise Blocked('snapshot_too_large')
            total += len(old[0]) if old else 0
        if new and (name in context or old != new):
            files[name], modes[name] = new
            total += len(new[0])
        if total + len(diff) > MAX_BYTES:
            raise Blocked('snapshot_too_large')
    if base and job.target_mode == 'committed' and changed - binaries:
        # Literal paths, even when attributes would force a binary file to diff as text.
        paths = sorted(changed - binaries) if binaries else []
        diff.extend(git(repo.root, 'diff', '--full-index', '--no-renames', base, head, '--', *paths))
    commits = tuple(git(repo.root, 'rev-list', '--reverse', f'{base}..{head}').decode('ascii').split()) if base else ()
    metadata = git(repo.root, 'log', '--format=raw', '--no-patch', f'{base}..{head}') if base else b''
    if total + len(diff) + len(metadata) > MAX_BYTES:
        raise Blocked('snapshot_too_large')
    digest = hashlib.sha256()
    for item in (json.dumps(read_fields(job), sort_keys=True).encode(), base, head, repo.key, repo.worktree_id,
                 json.dumps(modes, sort_keys=True).encode(), json.dumps(before_modes, sort_keys=True).encode(), bytes(diff), metadata):
        value = item if isinstance(item, bytes) else str(item).encode()
        digest.update(len(value).to_bytes(8, 'big') + value)
    for mapping in (files, before, material):
        for name, value in sorted(mapping.items()):
            path = os.fsencode(name)
            digest.update(len(path).to_bytes(8, 'big') + path + len(value).to_bytes(8, 'big') + value)
    return Snapshot(repo, job, base, head, files, material, before, bytes(diff), commits, metadata,
                    digest.hexdigest(), modes, before_modes, frozenset(tracked), frozenset(binaries))


def unchanged(snapshot: Snapshot) -> bool:
    try:
        return freeze(snapshot.repo, snapshot.job) == snapshot
    except (Blocked, OSError, ValueError):
        return False
