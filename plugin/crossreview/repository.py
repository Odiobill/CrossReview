"""Local Git identity and verified checkout selection."""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
from selectors import EVENT_READ, PollSelector
import subprocess
from time import monotonic

from .contracts import Blocked


INVENTORY_TIMEOUT = 10.0


@dataclass(frozen=True)
class Repo:
    root: Path
    common: Path
    key: str
    worktree_id: str
    head: str | None


def _inventory_output(proc, limit):
    """Bound both output and elapsed time, including Git waiting on an ignore file."""
    deadline = monotonic() + INVENTORY_TIMEOUT
    data = bytearray()
    try:
        with PollSelector() as selector:
            selector.register(proc.stdout, EVENT_READ)
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise Blocked('incomplete_inventory')
                chunk = os.read(proc.stdout.fileno(), min(65536, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > limit:
                    raise Blocked('snapshot_too_large')
        return bytes(data), proc.wait(timeout=deadline - monotonic())
    except subprocess.TimeoutExpired as exc:
        raise Blocked('incomplete_inventory') from exc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def git(root: Path, *args: str, inventory_limit: int | None = None) -> bytes:
    """Use Git plumbing with ambient Git configuration and overrides removed."""
    env = {
        'PATH': os.defpath,
        'LC_ALL': 'C',
        'GIT_CONFIG_NOSYSTEM': '1',
        'GIT_CONFIG_GLOBAL': '/dev/null',
        'GIT_OPTIONAL_LOCKS': '0',
        'GIT_NO_LAZY_FETCH': '1',
        'GIT_NO_REPLACE_OBJECTS': '1',
        'GIT_TERMINAL_PROMPT': '0',
        'GIT_LITERAL_PATHSPECS': '1',
    }
    if args and args[0] == 'merge-base':
        # A local graft can fabricate a parent even with replacement refs disabled.
        env['GIT_GRAFT_FILE'] = '/dev/null'
    if args and args[0] in ('diff', 'show', 'log', 'diff-tree', 'diff-index', 'diff-files'):
        args = (args[0], '--no-ext-diff', '--no-textconv', *args[1:])
    command = ['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
               '-c', 'diff.external=', '-c', 'core.fsmonitor=false',
               '-c', 'protocol.allow=never', *args]
    try:
        if inventory_limit is None:
            return subprocess.check_output(command, env=env, stdin=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL)
        # A warning (e.g. unreadable directories) can accompany exit 0.
        # NUL-delimited inventories reject lines. The --debug index parser
        # consumes the entire structured output and rejects extra lines.
        if args[0] == 'check-ignore' or '--ignored' in args:
            del env['GIT_LITERAL_PATHSPECS']
        with subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            data, status = _inventory_output(proc, inventory_limit)
            if args[0] == 'config' and args[-1] == 'core.ignoreCase':
                if status or data != b'false\n':
                    raise Blocked('unsupported_ignore_case')
                return data
            if args[0] in ('check-ignore', 'config'):
                if status == 1 and not data:
                    return b''
                raise Blocked('ignored_path' if args[0] == 'check-ignore' else 'unsupported_excludes')
            debug_index = args[0] == 'ls-files' and '--debug' in args
            if status or (not debug_index and data and (b'\n' in data or not data.endswith(b'\0'))):
                raise Blocked('incomplete_inventory')
            return data
    except (OSError, subprocess.CalledProcessError) as exc:
        if (args == ('symbolic-ref', '-q', '--no-recurse', 'HEAD')
                and isinstance(exc, subprocess.CalledProcessError) and exc.returncode == 1):
            return b''  # Only this exit status identifies a detached HEAD.
        raise Blocked('repository-unavailable') from exc


def checkout_identity(repo: Repo) -> tuple[os.stat_result, os.stat_result, str | None]:
    """Identify both directories and the exact local ref, including linked worktrees."""
    try:
        root = repo.root.stat()
        admin = _git_path(repo.root, '--git-dir').stat()
        raw = git(repo.root, 'symbolic-ref', '-q', '--no-recurse', 'HEAD')
        ref = raw.decode('utf-8').removesuffix('\n') if raw else None
        # A local branch can itself be symbolic, redirecting writes to a different branch.
        if ref is not None and (not ref.startswith('refs/heads/')
                                or raw != git(repo.root, 'symbolic-ref', '-q', 'HEAD')):
            raise Blocked('unsupported_plan_ref')
        if _identity(repo.root) != repo:
            raise Blocked('ambiguous-worktree')
        return root, admin, ref
    except (OSError, RuntimeError, ValueError) as exc:
        raise Blocked('repository-unavailable') from exc


def _git_path(root: Path, option: str) -> Path:
    raw = git(root, 'rev-parse', '--path-format=absolute', option)
    return Path(os.fsdecode(raw.removesuffix(b'\n'))).resolve(strict=True)


def _digest(*values: object) -> str:
    return hashlib.sha256(b'\0'.join(os.fsencode(str(value)) for value in values)).hexdigest()


def _common_identity(root: Path) -> tuple[Path, str]:
    common = _git_path(root, '--git-common-dir')
    identity = common.stat()
    return common, _digest(common, identity.st_dev, identity.st_ino)


def git_identity(primary: Path) -> tuple[Path, str]:
    """Find the checkout and its common identity, including unborn branches."""
    try:
        root = _git_path(primary, '--show-toplevel')
        _, key = _common_identity(root)
        return root, key
    except (OSError, RuntimeError, ValueError) as exc:
        raise Blocked('repository-unavailable') from exc


def _identity(primary: Path, *, require_head: bool = True) -> Repo:
    try:
        root = _git_path(primary, '--show-toplevel')
        common, key = _common_identity(root)
        directory = _git_path(root, '--git-dir')
        head = (git(root, 'rev-parse', '--verify', 'HEAD^{commit}').decode('ascii').strip()
                if require_head else None)
        return Repo(root, common, key,
                    _digest(root, directory), head)
    except (OSError, RuntimeError, ValueError) as exc:
        raise Blocked('repository-unavailable') from exc


def _registered(repo: Repo) -> dict[str, Path]:
    result = {}
    raw = git(repo.root, 'worktree', 'list', '--porcelain', '-z')
    for record in raw.split(b'\0\0'):
        fields = record.split(b'\0')
        if not fields[0].startswith(b'worktree ') or b'bare' in fields:
            continue
        if any(field.startswith(b'prunable') for field in fields):
            continue
        path = Path(os.fsdecode(fields[0][len(b'worktree '):]))
        # Git reports the administrative directory for an absorbed submodule's
        # primary worktree. Resolve it through the already verified checkout.
        if path == repo.common and _git_path(repo.root, '--git-dir') == repo.common:
            path = repo.root
        try:
            member = _identity(path, require_head=False)
        except Blocked:
            continue
        if member.root != path or member.key != repo.key:
            continue
        if member.worktree_id in result:
            raise Blocked('ambiguous-worktree')
        result[member.worktree_id] = member.root
    if result.get(repo.worktree_id) != repo.root:
        raise Blocked('unregistered-worktree')
    return result


def registered(primary: Path) -> dict[str, Path]:
    return _registered(_identity(primary, require_head=False))


def resolve(primary: Path, worktree_id: str | None, *, require_head: bool = True) -> Repo:
    """Only passive discovery and withdrawal can use a registered checkout without a commit."""
    repo = _identity(primary, require_head=require_head)
    members = _registered(repo)
    selected = repo.worktree_id if worktree_id is None else worktree_id
    if selected not in members:
        raise Blocked('unregistered-worktree')
    target = _identity(members[selected], require_head=require_head)
    if (target.key != repo.key or target.worktree_id != selected or
            target.root != members[selected] or _identity(primary, require_head=require_head) != repo or
            _registered(target) != members):
        raise Blocked('ambiguous-worktree')
    return target
