"""Freeze explicitly selected Git and worktree material before disclosure."""

from dataclasses import asdict, dataclass
import difflib
import hashlib
import json
import os
from pathlib import PurePosixPath
import stat

from .contracts import Assignment, Blocked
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


def _path(name: str) -> tuple[str, ...]:
    path = PurePosixPath(name)
    if (path.is_absolute() or not path.parts or str(path) != name or
            any(part == '..' or part.lower() == '.git' for part in path.parts) or
            '\\' in name or '\0' in name):
        raise Blocked('invalid_path')
    return path.parts


def _read(repo: Repo, name: str, missing: bool = False) -> tuple[bytes, str] | None:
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
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                raise Blocked('unsupported_file')
            contents = stream.read(MAX_BYTES + 1)
            if len(contents) > MAX_BYTES:
                raise Blocked('snapshot_too_large')
            return contents, '100755' if info.st_mode & stat.S_IXUSR else '100644'
    except FileNotFoundError as exc:
        if missing:
            return None
        raise Blocked('missing_material') from exc
    except OSError as exc:
        raise Blocked('unsupported_file') from exc
    finally:
        os.close(directory)


def _revision(repo: Repo, ref: str) -> str:
    return git(repo.root, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode('ascii').strip()


def _tree(repo: Repo, revision: str) -> dict[str, tuple[str, str]]:
    result = {}
    for record in git(repo.root, 'ls-tree', '-r', '-z', revision).split(b'\0'):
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
    prior = _tree(repo, base) if base else {}
    current = _tree(repo, head)
    changed = {name for name in prior.keys() | current.keys() if prior.get(name) != current.get(name)} if base else set()
    if job.target_mode == 'working':
        tracked = {os.fsdecode(name) for name in git(repo.root, 'ls-files', '-z').split(b'\0') if name}
        changed |= tracked | prior.keys()
        if set(job.untracked_paths) & tracked:
            raise Blocked('invalid_scope')
    context = set(job.context_paths)
    artifacts = set(job.artifact_paths) | set(roles.values())
    if job.target_mode == 'draft':
        changed = set()
        artifacts |= context
        context = set()
        if not artifacts:
            raise Blocked('missing_material')
    if job.untracked_paths and job.target_mode != 'working':
        raise Blocked('invalid_scope')
    changed |= set(job.untracked_paths)
    if len(changed | context | artifacts) > MAX_FILES:
        raise Blocked('snapshot_too_large')
    files, before, material, modes, before_modes = {}, {}, {}, {}, {}
    diff = bytearray(git(repo.root, 'diff', '--binary', '--full-index', '--no-renames', base, head)
                     if base and job.target_mode == 'committed' else b'')
    total = 0
    for name in sorted(changed | context | artifacts):
        old = _blob(repo, prior, name) if name in changed else None
        if name in artifacts:
            artifact = _read(repo, name)
            material[name] = artifact[0]
            total += len(artifact[0])
        if job.target_mode == 'draft':
            new = None
        elif job.target_mode == 'working' and name not in tracked | context | artifacts | set(job.untracked_paths):
            new = None
        elif job.target_mode == 'working':
            new = _read(repo, name, missing=name in changed and name not in artifacts and name not in context and name not in job.untracked_paths)
            if name in current:
                _path(name)
                if current[name][0] not in ('100644', '100755'):
                    raise Blocked('unsupported_file')
        else:
            new = _blob(repo, current, name) if name in changed | context else None
        if name in context and new is None:
            raise Blocked('missing_material')
        if name in changed and old != new:
            if old:
                before[name], before_modes[name] = old
            if job.target_mode == 'working':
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
    commits = tuple(git(repo.root, 'rev-list', '--reverse', f'{base}..{head}').decode('ascii').split()) if base else ()
    metadata = git(repo.root, 'log', '--format=raw', '--no-patch', f'{base}..{head}') if base else b''
    if total + len(diff) + len(metadata) > MAX_BYTES:
        raise Blocked('snapshot_too_large')
    digest = hashlib.sha256()
    for item in (json.dumps(asdict(job), sort_keys=True).encode(), base, head, repo.key, repo.worktree_id,
                 json.dumps(modes, sort_keys=True).encode(), json.dumps(before_modes, sort_keys=True).encode(), bytes(diff), metadata):
        value = item if isinstance(item, bytes) else str(item).encode()
        digest.update(len(value).to_bytes(8, 'big') + value)
    for mapping in (files, before, material):
        for name, value in sorted(mapping.items()):
            path = os.fsencode(name)
            digest.update(len(path).to_bytes(8, 'big') + path + len(value).to_bytes(8, 'big') + value)
    return Snapshot(repo, job, base, head, files, material, before, bytes(diff), commits, metadata, digest.hexdigest(), modes, before_modes)


def unchanged(snapshot: Snapshot) -> bool:
    try:
        return freeze(snapshot.repo, snapshot.job) == snapshot
    except (Blocked, OSError, ValueError):
        return False
