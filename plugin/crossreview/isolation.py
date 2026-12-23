"""Private Linux views and bounded lifetime for confined sessions."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
from typing import BinaryIO

from .contracts import Blocked
from .provider import (MODEL, Destination, diagnostic_binary, inspect_provider,
                       installed_header, require_ready, settings)
from .quota import _in_repository
from .screen import Package, materialize


_Identity = tuple[int, int, int]
_ETC = Path('/etc')
_SYSTEM_UID = 0
_TEMP = Path('/tmp')
_PROFILE = '/home/session/.gemini/antigravity-cli'


def _system_files() -> tuple[Path, Path]:
    """Support only the system layout used by the empty-session trial."""
    resolver = _ETC / 'resolv.conf'
    pem = _ETC / 'ssl/cert.pem'
    bundle = pem.resolve(strict=True)
    if not bundle.is_relative_to(_ETC / 'ca-certificates'):
        raise Blocked('unsafe_personal_runtime')
    for path in (resolver, bundle, pem):
        for parent in path.parents:
            info = parent.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != _SYSTEM_UID
                    or info.st_mode & 0o022):
                raise Blocked('unsafe_personal_runtime')
            if parent == _ETC:
                break
        info = path.lstat()
        if info.st_uid != _SYSTEM_UID or info.st_nlink != 1:
            raise Blocked('unsafe_personal_runtime')
        if path == pem:
            if not stat.S_ISLNK(info.st_mode):
                raise Blocked('unsafe_personal_runtime')
        elif not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not info.st_size:
            raise Blocked('unsafe_personal_runtime')
    return resolver, bundle


@dataclass(frozen=True)
class _PersonalRuntime:
    """Internally supplied candidate. No host profile is accepted."""
    binary: Path
    bus: Path

    def sources(self) -> tuple[Path, ...]:
        if not _has_bubblewrap():
            raise Blocked('bubblewrap_unavailable')
        cli = shutil.which('agy')
        if not cli:
            raise Blocked('provider_unavailable')
        binary = diagnostic_binary(cli)
        if (binary is None or binary != self.binary or binary.stat().st_uid not in (0, os.getuid())
                or binary.stat().st_mode & 0o022):
            raise Blocked('untrusted_installation')
        parent = self.bus.parent.stat()
        if (not self.bus.is_absolute() or self.bus.resolve(strict=True) != self.bus
                or not self.bus.is_socket() or self.bus.stat().st_nlink != 1
                or self.bus.stat().st_uid != os.getuid() or _in_repository(self.bus)
                or parent.st_uid != os.getuid() or parent.st_mode & 0o077):
            raise Blocked('unsafe_personal_runtime')
        return binary, self.bus, *_system_files()

    def inspect(self) -> tuple[_Identity, ...]:
        return tuple(_identity(path.stat()) for path in self.sources())


def _check_profile_mounts(staging: Path | None = None) -> None:
    # Bind mounts can hide a repository ancestor without changing st_dev.
    # Check at enrollment and launch, never on the heartbeat path.
    root_seen = False
    try:
        with Path('/proc/self/mountinfo').open('rb') as mounts:
            for line in mounts:
                _, _, _, source, target, _ = line.split(b' ', 5)
                # Linux escapes whitespace and backslashes as octal bytes.
                target = re.sub(rb'\\([0-7]{3})', lambda m: bytes([int(m[1], 8)]), target)
                mount = Path(os.fsdecode(target))
                if not mount.is_absolute():
                    raise Blocked('unsafe_personal_runtime')
                if target == b'/':
                    root_seen = True
                if mount == _TEMP and source != b'/':
                    raise Blocked('unsafe_personal_runtime')
                if (mount in (_ETC, _ETC / 'resolv.conf', _ETC / 'ssl', _ETC / 'ssl/cert.pem')
                        or mount.is_relative_to(_ETC / 'ca-certificates')):
                    raise Blocked('unsafe_personal_runtime')
                if staging and (mount.is_relative_to(staging) or
                                (mount not in (Path('/'), _TEMP) and staging.is_relative_to(mount))):
                    raise Blocked('unsafe_personal_runtime')
    except (OSError, ValueError) as exc:
        raise Blocked('unsafe_personal_runtime') from exc
    if not root_seen:
        raise Blocked('unsafe_personal_runtime')


def _identity(info: os.stat_result) -> _Identity:
    return info.st_dev, info.st_ino, info.st_ctime_ns


@dataclass
class SessionProcess:
    process: subprocess.Popen
    root: Path
    staging: Path
    stdin: BinaryIO
    stdout: BinaryIO
    _drain: threading.Thread

    @property
    def exit_status(self) -> int | None:
        return self.process.poll()

    def shutdown(self) -> None:
        # Kill the group even if its original leader has already exited.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.process.pid, sig)
            except ProcessLookupError:
                break
            if sig == signal.SIGTERM:
                try:
                    self.process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
        self.process.wait(timeout=2)
        self.stdin.close()
        self.stdout.close()
        self._drain.join(timeout=1)


def _command(executable: str, root: Path, binary: Path, args: list[str],
             readonly_mounts: tuple[tuple[Path, str], ...] = (), *,
             personal_fds: dict[str, int] | None = None) -> list[str]:
    command = [executable, '--unshare-all', '--die-with-parent', '--new-session',
               '--clearenv', '--setenv', 'HOME', '/home/session', '--setenv', 'PATH', '/bin',
               '--setenv', 'TMPDIR', '/tmp', '--setenv', 'LANG', 'C',
               '--setenv', 'AGY_CLI_DISABLE_AUTO_UPDATE', '1',
               '--dir', '/home/session', '--dir', '/bin', '--dir', '/usr',
               '--tmpfs', '/tmp', '--dev', '/dev', '--proc', '/proc']
    for path in ('/usr/lib', '/usr/lib64', '/lib', '/lib64'):
        if Path(path).exists():
            if Path(path).is_symlink():
                command += ['--symlink', os.readlink(path), path]
            else:
                command += ['--ro-bind', path, path]
    if personal_fds:
        command += ['--share-net', '--setenv', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/session/bus']
        for target, fd in personal_fds.items():
            command += ['--bind-fd' if target == _PROFILE else '--ro-bind-fd', str(fd), target]
    else:
        command += ['--ro-bind', str(binary), '/bin/session',
                    '--ro-bind', str(root / 'project'), '/project',
                    '--ro-bind', str(root / 'settings.json'), '/home/session/settings.json']
    command += ['--chdir', '/project']
    for source, target in readonly_mounts:
        command += ['--ro-bind', str(source), target]
    return command + ['--', '/bin/session', *args]


def _start(command: list[str], root: Path, *, pass_fds: tuple[int, ...] = ()) -> SessionProcess:
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True, env={}, pass_fds=pass_fds)
    except OSError as exc:
        raise Blocked('confinement_startup_failed') from exc

    def discard() -> None:
        with process.stderr as stream:
            while stream.read(4096):
                pass

    drain = threading.Thread(target=discard, daemon=True)
    drain.start()
    return SessionProcess(process, Path('/project'), root, process.stdin, process.stdout, drain)


@contextmanager
def _staging(*, personal: bool = False):
    if personal:
        # Never let TMPDIR direct the personal profile or project into a checkout.
        temp = _TEMP.lstat()
        if (not stat.S_ISDIR(temp.st_mode) or temp.st_uid not in (0, os.getuid())
                or (temp.st_mode & 0o022 and not temp.st_mode & stat.S_ISVTX)
                or _in_repository(_TEMP)):
            raise Blocked('unsafe_personal_runtime')
    with tempfile.TemporaryDirectory(prefix='crossreview-', dir=_TEMP if personal else None) as name:
        root = Path(name)
        try:
            (root / 'settings.json').write_text(json.dumps(settings()), encoding='utf-8')
            (root / 'settings.json').chmod(0o400)
            yield root
        finally:
            # materialize makes directories owner-read-only. Restore only our own view.
            project = root / 'project'
            if not project.is_symlink():
                for path in [project, *project.rglob('*')]:
                    if not path.is_symlink() and path.is_dir():
                        path.chmod(0o700)


_BWRAP = '/usr/bin/bwrap'


def _has_bubblewrap() -> bool:
    return shutil.which('bwrap') == _BWRAP and installed_header(Path(_BWRAP)).startswith(b'\x7fELF')


def confinement_status() -> str:
    """Anonymous diagnostic, with no source, account, network or retained stderr."""
    try:
        if not _has_bubblewrap():
            return 'bubblewrap_unavailable'
        with _staging() as root:
            (root / 'project').mkdir()
            session = _start(_command(_BWRAP, root, Path('/usr/bin/true'), []), root)
            try:
                result = session.process.wait(timeout=3)
                return 'ready' if result == 0 else 'namespace_unavailable'
            finally:
                session.shutdown()
    except (Blocked, subprocess.TimeoutExpired, OSError, RuntimeError, ValueError):
        return 'namespace_unavailable'


class ConfinementCheck:
    """One local probe, reportable by doctor and valid for a single launch."""

    def __init__(self):
        self._status = confinement_status()

    @property
    def status(self) -> str:
        return self._status

    def consume(self) -> None:
        if self._status != 'ready':
            raise Blocked(self._status)
        self._status = 'confinement_check_used'


def _personal_mounts(stack: ExitStack, personal: _PersonalRuntime, expected: tuple[_Identity, ...],
                     root: Path, package: Package) -> tuple[dict[str, int], dict[Path, _Identity]]:
    _check_profile_mounts(root)
    if (root.parent != _TEMP or root.resolve(strict=True) != root or _in_repository(root)
            or root.is_relative_to(personal.bus.parent)):
        raise Blocked('unsafe_personal_runtime')
    profile = root / 'profile'
    profile.mkdir(mode=0o700)
    hosts = root / 'hosts'
    with hosts.open('xb') as stream:
        stream.write(b'127.0.0.1 localhost\n::1 localhost\n')

    for directory in (root, profile):
        info = directory.lstat()
        if info.st_uid != os.getuid() or info.st_mode != (stat.S_IFDIR | 0o700):
            raise Blocked('unsafe_personal_runtime')
    if any(profile.iterdir()):
        raise Blocked('unsafe_personal_runtime')

    sources = personal.sources()
    cli, bus, resolver, bundle = sources
    project, policy = root / 'project', root / 'settings.json'
    staged = {path: _identity(path.lstat()) for path in (profile, hosts, policy)}
    materialize(package, project)
    staged[project] = _identity(project.lstat())
    identities = dict(zip(sources, expected, strict=True)) | staged
    mounts = {
        cli: ('/bin/session',),
        bus: ('/run/session/bus',),
        resolver: ('/etc/resolv.conf',),
        bundle: ('/etc/ssl/cert.pem', '/etc/ssl/certs/ca-certificates.crt'),
        profile: (_PROFILE,),
        hosts: ('/etc/hosts',),
        project: ('/project',),
        policy: ('/home/session/settings.json', _PROFILE + '/settings.json'),
    }
    fds = {}
    for source, targets in mounts.items():
        fd = os.open(source, os.O_PATH | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if _identity(info) != identities[source] or stat.S_ISLNK(info.st_mode):
            raise Blocked('personal_runtime_changed')
        fds[targets[0]] = fd
        # Bubblewrap consumes a separate descriptor for each destination.
        for target in targets[1:]:
            fds[target] = os.dup(fd)
            stack.callback(os.close, fds[target])
    return fds, staged


def _verify_project(project_fd: int, package: Package) -> None:
    # materialize verified these frozen bytes against the screened manifest.
    files = dict(package.files)
    directories = {str(parent) for name in files for parent in Path(name).parents}
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

    def visit(parent_fd: int, name: str, relative: str) -> None:
        directory = os.open(name, flags | os.O_DIRECTORY, dir_fd=parent_fd)
        try:
            info = os.fstat(directory)
            if info.st_mode != (stat.S_IFDIR | 0o500) or info.st_uid != os.getuid():
                raise Blocked('package_changed')
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = relative + entry.name
                    if path in directories:
                        directories.remove(path)
                        visit(directory, entry.name, path + '/')
                        continue
                    data = files.pop(path, None)
                    if data is None or not entry.is_file(follow_symlinks=False):
                        raise Blocked('package_changed')
                    fd = os.open(entry.name, flags, dir_fd=directory)
                    with os.fdopen(fd, 'rb') as stream:
                        meta = os.fstat(fd)
                        if (meta.st_mode != (stat.S_IFREG | 0o400) or meta.st_uid != os.getuid()
                                or meta.st_nlink != 1 or meta.st_size != len(data)
                                or stream.read(len(data) + 1) != data):
                            raise Blocked('package_changed')
        finally:
            os.close(directory)

    try:
        directories.discard('.')
        visit(project_fd, '.', '')
    except OSError as exc:
        raise Blocked('package_changed') from exc
    if files or directories:
        raise Blocked('package_changed')


@contextmanager
def _confined(package: Package, binary: Path, args: list[str], authorized: Callable[[], bool],
              readonly_mounts: tuple[tuple[Path, str], ...] = (), *, check: ConfinementCheck | None = None,
              personal: _PersonalRuntime | None = None, expected: tuple[_Identity, ...] = ()):
    if check is None:
        check = ConfinementCheck()
    elif type(check) is not ConfinementCheck:
        raise Blocked('invalid_confinement_check')
    check.consume()
    with _staging(personal=personal is not None) as root:
        with ExitStack() as stack:
            if personal:
                fds, staged = _personal_mounts(stack, personal, expected, root, package)
            else:
                fds = {}
                materialize(package, root / 'project')
            command = _command(_BWRAP, root, binary, args, readonly_mounts, personal_fds=fds)
            if not authorized():
                raise Blocked('authorization_withdrawn')
            if personal:
                def staged_unchanged():
                    return all(_identity(path.lstat()) == identity for path, identity in staged.items())

                if not staged_unchanged():
                    raise Blocked('personal_runtime_changed')
                _check_profile_mounts(root)
                _verify_project(fds['/project'], package)
                # Recheck revocation after walking the staged tree, just before launch.
                if not authorized():
                    raise Blocked('authorization_withdrawn')
                # Bind only the checked objects, even if a pathname changes during startup.
                if personal.inspect() != expected or not staged_unchanged():
                    raise Blocked('personal_runtime_changed')
                session = _start(command, root, pass_fds=tuple(fds.values()))
            else:
                session = _start(command, root)
        try:
            yield session
        finally:
            session.shutdown()


def _provider_arguments() -> list[str]:
    # The requested model is also verified against the ACP session before prompting.
    return ['--settings', json.dumps(settings()), '--model', MODEL, 'acp', '--sandbox', '--disable-telemetry',
            '--include-default-customizations=false']


def _verified_runtime() -> Path:
    # The installed wrapper is discoverable, but the official runtime, minimum
    # sign-in facilities and effective settings are not yet verified together.
    raise Blocked('provider_sign_in_isolation_unverified')


@contextmanager
def sandbox(package: Package, destination: Destination, authorized: Callable[[], bool]):
    if require_ready(inspect_provider()) != destination:
        raise Blocked('provider_not_ready')
    binary = _verified_runtime()
    with _confined(package, binary, _provider_arguments(), authorized) as session:
        yield session
