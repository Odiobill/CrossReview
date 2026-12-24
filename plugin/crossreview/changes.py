"""Local net-change observation for one writable delegation."""

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import PurePosixPath
import stat

from . import snapshot
from .contracts import Assignment, Blocked, validate_implementation
from .repository import Repo, git, resolve


Entry = tuple[str, str]  # Git mode and raw blob object ID
Preimage = tuple[bytes, str]  # selected working contents and mode
INVENTORY_LIMIT = 64 * 1024 * 1024
MAX_RESPONSE = 1024 * 1024
# Git CE_VALID (assume unchanged) and CE_INTENT_TO_ADD affect staging semantics.
LOGICAL_FLAGS = 0x8000 | (1 << 29)


@dataclass(frozen=True)
class Checkout:
    identity: tuple[int, ...]
    branch: bytes
    head: str
    index: dict[str, tuple[Entry, int]]


@dataclass(frozen=True)
class Baseline:
    repo: Repo
    job: Assignment
    checkout: Checkout
    files: dict[str, Entry | None]
    preimages: dict[str, Preimage | None]
    excludes: str | None
    fingerprint: str


def _identity(repo):
    root = repo.root.lstat()
    marker = (repo.root / '.git').lstat()
    if not stat.S_ISDIR(root.st_mode) or stat.S_ISLNK(marker.st_mode):
        raise Blocked('repository_changed')
    return root.st_dev, root.st_ino, marker.st_dev, marker.st_ino


def _checkout(repo, expected=None, *, resolved=None):
    identity = _identity(repo)
    if expected is not None and identity != expected:
        raise Blocked('repository_changed')
    current = resolved if resolved is not None else resolve(repo.root, repo.worktree_id)
    if replace(current, head=repo.head) != repo:
        raise Blocked('repository_changed')
    branch = git(repo.root, 'rev-parse', '--symbolic-full-name', 'HEAD')
    index = {}
    for name, entry, sparse, _, flags in snapshot._index(repo, inventory_limit=INVENTORY_LIMIT):
        # The shared parser rejects unmerged stages. Sparse paths and names
        # unsuitable for the bounded inventory remain unsupported.
        if sparse or '\n' in name:
            raise Blocked('unsupported_index')
        name.encode('utf-8')
        index[name] = entry, flags & LOGICAL_FLAGS
    return Checkout(identity, branch, current.head, index)


def stable(before: Baseline, *, resolved: Repo | None = None) -> bool:
    """Allow working edits. Only reuse a resolution from this same authority check."""
    try:
        return _checkout(before.repo, before.checkout.identity, resolved=resolved) == before.checkout
    except (Blocked, OSError, ValueError):
        return False


def _stamp(repo, name):
    """Check individual paths again at the end of the scan, including absence."""
    try:
        with snapshot._parent(repo, name) as (directory, leaf):
            info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Blocked('unsupported_file')
        return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Blocked('unsupported_file') from exc


def _inventory(repo):
    # Case folding can hide additional names and alter ignore rules on Linux.
    git(repo.root, 'config', '--type=bool', '--default=false', '--get', 'core.ignoreCase',
        inventory_limit=INVENTORY_LIMIT)
    git(repo.root, 'config', '--get', 'core.excludesFile', inventory_limit=INVENTORY_LIMIT)
    admin = replace(repo, root=repo.common)
    local = (snapshot._read(admin, 'info/exclude', limit=INVENTORY_LIMIT)
             if _stamp(admin, 'info/exclude') else None)
    excludes = hashlib.sha256(local[0]).hexdigest() if local else None
    args = ('ls-files', '--others', '--exclude-standard', '-z')
    raw = git(repo.root, *args, inventory_limit=INVENTORY_LIMIT)
    # A .gitignore may itself be ignored while still hiding other additions.
    rules = git(repo.root, *args, '--ignored', '--', ':(glob)**/.gitignore',
                inventory_limit=INVENTORY_LIMIT)
    return {name.decode() for name in (raw + rules).split(b'\0') if name}, excludes


def _entry(raw: Preimage, head: str) -> Entry:
    data, mode = raw
    digest = hashlib.sha256() if len(head) == 64 else hashlib.sha1(usedforsecurity=False)
    digest.update(f'blob {len(data)}\0'.encode())
    digest.update(data)
    return mode, digest.hexdigest()


def _disk(repo, name, old, staged, selected, required):
    if any(item and item[0] not in ('100644', '100755') for item in (old, staged)):
        raise Blocked('unsupported_file')
    stamp = _stamp(repo, name)
    # Stream clean unselected blobs even when they exceed the material budget.
    if stamp and not selected and old and old == staged and stamp[-1] > snapshot.MAX_BYTES:
        if not snapshot._matches_blob(repo, name, old):
            raise Blocked('snapshot_too_large')
        return stamp, None, old
    raw = snapshot._read(repo, name, missing=not required)
    return stamp, raw, _entry(raw, repo.head) if raw else None


def _scan(repo, job, checkout, previous=(), limitations=None):
    tree = snapshot._tree(repo, checkout.head, inventory_limit=INVENTORY_LIMIT)
    untracked, excludes = _inventory(repo)
    selected = set(job.write_paths + job.context_paths)
    index = checkout.index
    names = tree.keys() | index.keys() | selected | untracked | set(previous)
    if len(untracked | selected) > snapshot.MAX_FILES:
        raise Blocked('snapshot_too_large')
    files, preimages, dirty, stamps = {}, {}, set(), {}
    total = 0
    for name in sorted(names):
        old = tree.get(name)
        staged = index[name][0] if name in index else None
        try:
            stamps[name], raw, disk = _disk(repo, name, old, staged, name in selected, name in untracked)
        except Blocked as error:
            if limitations is None:
                raise
            if error.code not in limitations:
                limitations.append(error.code)
            continue
        files[name] = disk
        if name in selected:
            preimages[name] = raw
        if old != staged or staged != disk:
            dirty.add(name)
            # Charge unique historical content even for a deletion or a staged
            # change reversed on disk. Never invoke clean or smudge filters.
            for oid in {item[1] for item in (old, staged) if item} - ({disk[1]} if disk else set()):
                total += int(git(repo.root, 'cat-file', '-s', oid))
        if raw and (name in selected or name in dirty):
            total += len(raw[0])
        if total > snapshot.MAX_BYTES or len(dirty) > snapshot.MAX_FILES:
            raise Blocked('snapshot_too_large')
    if len(dirty | selected) > snapshot.MAX_FILES:
        raise Blocked('snapshot_too_large')
    if limitations is None:
        for name in selected - tree.keys():
            # check-ignore rejects GIT_LITERAL_PATHSPECS. Anchor a leading colon
            # after ./ so Git checks the exact filename without pathspec magic.
            git(repo.root, 'check-ignore', '--no-index', '--', './' + name, inventory_limit=INVENTORY_LIMIT)
    if (_checkout(repo, checkout.identity) != checkout or _inventory(repo) != (untracked, excludes)
            or any(_stamp(repo, name) != stamp for name, stamp in stamps.items())):
        raise Blocked('inputs_changed')
    return files, preimages, dirty, excludes


def capture(repo: Repo, job: Assignment) -> Baseline:
    validate_implementation(job)
    if job.kind != 'implement' or job.worktree_id not in (None, repo.worktree_id):
        raise Blocked('invalid_implementation')
    try:
        checkout = _checkout(repo)
        if checkout.head != repo.head:
            raise Blocked('head_changed')
        files, preimages, dirty, excludes = _scan(repo, job, checkout)
        if any(preimages[name] is None for name in job.context_paths):
            raise Blocked('missing_material')
        overlap = dirty.intersection(job.write_paths).difference(job.include_existing)
        if overlap:
            raise Blocked('existing_edits', tuple(sorted(overlap)))
        frozen = (repo.key, repo.worktree_id, asdict(job), checkout.identity, checkout.branch.hex(),
                  checkout.head, checkout.index, files, excludes)
        fingerprint = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()
        return Baseline(repo, job, checkout, files, preimages, excludes, fingerprint)
    except (OSError, ValueError) as exc:
        raise Blocked('incomplete_inventory') from exc


def _fingerprint(raw):
    return dict(sha256=hashlib.sha256(raw[0]).hexdigest(), mode=raw[1]) if raw else None


def _change(old, new):
    if not old:
        kind = 'added'
    elif not new:
        kind = 'deleted'
    else:
        kind = 'modified' if old[1] != new[1] else 'mode_changed'
    return dict(kind=kind, before_mode=old and old[0], after_mode=new and new[0])


def observe(before: Baseline) -> dict:
    """Describe net working changes without claiming who made them."""
    limitations, changes = [], {}
    assigned = {name: dict(before=_fingerprint(before.preimages[name])) for name in before.job.write_paths}
    try:
        checkout = _checkout(before.repo, before.checkout.identity)
        for key in ('branch', 'head', 'index'):
            if getattr(checkout, key) != getattr(before.checkout, key):
                limitations.append(key + '_changed')
        files, preimages, _, excludes = _scan(before.repo, before.job, checkout, before.files, limitations)
        for name in sorted(files):
            old, new = before.files.get(name), files[name]
            if old != new:
                changes[name] = _change(old, new)
        for name in assigned.keys() & preimages.keys():
            assigned[name]['after'] = _fingerprint(preimages[name])
        if excludes != before.excludes or any(PurePosixPath(name).name == '.gitignore' for name in changes):
            limitations.append('ignore_rules_changed')
    except Blocked as error:
        limitations.append(error.code)
    except (OSError, ValueError):
        limitations.append('incomplete_inventory')
    truncated = False
    while True:
        result = dict(complete=not limitations, limitations=limitations, changed_paths=list(changes),
                      unexpected_paths=sorted(changes.keys() - set(before.job.write_paths)),
                      changes=changes, assigned=assigned, truncated=truncated)
        if len(json.dumps(result)) <= MAX_RESPONSE:
            return result
        if not truncated:
            limitations.append('observation_truncated')
            truncated = True
        largest = changes if len(changes) >= len(assigned) else assigned
        for _ in range((len(largest) + 1) // 2):
            largest.popitem()
