"""Private Linux views and bounded lifetime for confined sessions."""

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import fcntl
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
from .screen import Package, materialize, verify_package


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
        _terminate(self.process)
        self.stdin.close()
        self.stdout.close()
        self._drain.join(timeout=1)


def _terminate(process: subprocess.Popen) -> None:
    # Kill the group even if its original leader has already exited.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            try:
                process.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
    process.wait(timeout=2)


def _command(executable: str, root: Path, binary: Path, args: list[str],
             readonly_mounts: tuple[tuple[Path, str], ...] = (), *,
             personal_fds: dict[str, int] | None = None, project_args: int | None = None) -> list[str]:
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
        command += ['--share-net', '--setenv', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/session/bus',
                    '--tmpfs', '/project', '--args', str(project_args), '--remount-ro', '/project']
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

    try:
        drain = threading.Thread(target=discard, daemon=True)
        session = SessionProcess(process, Path('/project'), root, process.stdin, process.stdout, drain)
        drain.start()
        return session
    except BaseException as exc:
        # No session has reached the caller's shutdown handler yet.
        with process:
            _terminate(process)
        if isinstance(exc, (OSError, RuntimeError)):
            raise Blocked('confinement_startup_failed') from exc
        raise


_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def _mount_id(fd: int) -> int:
    # A same-device bind has its own mount ID. Check the descriptor we
    # actually traverse, even if a mount appeared after the launch checks.
    with Path(f'/proc/self/fdinfo/{fd}').open('rb') as info:
        for line in info:
            if line.startswith(b'mnt_id:'):
                return int(line.split(b':', 1)[1])
    raise Blocked('unsafe_personal_runtime')


def _open_cleanup_directory(parent: int, name: str, info: os.stat_result, mount: int) -> int:
    if info.st_mode & stat.S_IRUSR:
        return os.open(name, _DIRECTORY, dir_fd=parent)
    # O_PATH can pin an unreadable directory, but cannot itself be fchmod'd.
    pinned = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        if not os.path.samestat(info, os.fstat(pinned)) or _mount_id(pinned) != mount:
            raise Blocked('unsafe_personal_runtime')
        path = f'/proc/self/fd/{pinned}'
        os.chmod(path, 0o700)
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    finally:
        os.close(pinned)


def _empty_directory(fd: int, mount: int, profile: int | None = None) -> None:
    if _mount_id(fd) != mount:
        raise Blocked('unsafe_personal_runtime')
    # Read-only projects and private CLI caches may lack write or search access.
    if os.fstat(fd).st_mode & stat.S_IRWXU != stat.S_IRWXU:
        os.fchmod(fd, 0o700)
    names = os.listdir(fd)
    if profile is not None:
        # Require the pinned profile before removing anything else, even if it disappeared.
        names = ['profile'] + [name for name in names if name != 'profile']
    for name in names:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if name == 'profile' and profile is not None and not os.path.samestat(info, os.fstat(profile)):
            raise Blocked('unsafe_personal_runtime')
        if not stat.S_ISDIR(info.st_mode):
            os.unlink(name, dir_fd=fd)
            continue
        child = _open_cleanup_directory(fd, name, info, mount)
        try:
            if not os.path.samestat(info, os.fstat(child)):
                raise Blocked('unsafe_personal_runtime')
            _empty_directory(child, mount)
            os.rmdir(name, dir_fd=fd)
        finally:
            os.close(child)


@contextmanager
def _staging(*, personal: bool = False):
    if personal:
        # Never let TMPDIR direct the personal profile or project into a checkout.
        temp = _TEMP.lstat()
        if (not stat.S_ISDIR(temp.st_mode) or temp.st_uid not in (0, os.getuid())
                or (temp.st_mode & 0o022 and not temp.st_mode & stat.S_ISVTX)
                or _in_repository(_TEMP)):
            raise Blocked('unsafe_personal_runtime')
    # No TemporaryDirectory finalizer may retry recursive deletion after a refusal.
    with ExitStack() as stack:
        parent = _TEMP if personal else Path(tempfile.gettempdir())
        base = os.open(parent, os.O_PATH | os.O_DIRECTORY)
        stack.callback(os.close, base)
        mount = _mount_id(base)
        root = Path(tempfile.mkdtemp(prefix='crossreview-', dir=parent))
        directory = os.open(root.name, _DIRECTORY, dir_fd=base)
        stack.callback(os.close, directory)
        if _mount_id(directory) != mount:
            raise Blocked('unsafe_personal_runtime')
        profile = None
        try:
            if personal:
                try:
                    os.mkdir('profile', mode=0o700, dir_fd=directory)
                except FileExistsError as exc:
                    raise Blocked('unsafe_personal_runtime') from exc
                profile = os.open('profile', _DIRECTORY, dir_fd=directory)
                stack.callback(os.close, profile)
            policy = os.open('settings.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400, dir_fd=directory)
            with os.fdopen(policy, 'w', encoding='utf-8') as stream:
                json.dump(settings(), stream)
            yield root
        finally:
            try:
                entry = os.stat(root.name, dir_fd=base, follow_symlinks=False)
                if not os.path.samestat(entry, os.fstat(directory)):
                    raise Blocked('unsafe_personal_runtime')
                # If profile creation failed, no subtree belongs to this launch.
                if not personal or profile is not None:
                    _empty_directory(directory, mount, profile)
                os.rmdir(root.name, dir_fd=base)
            except (OSError, ValueError) as exc:
                raise Blocked('unsafe_personal_runtime') from exc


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
                     root: Path) -> tuple[dict[str, int], dict[Path, _Identity]]:
    _check_profile_mounts(root)
    if (root.parent != _TEMP or root.resolve(strict=True) != root or _in_repository(root)
            or root.is_relative_to(personal.bus.parent)):
        raise Blocked('unsafe_personal_runtime')
    profile = root / 'profile'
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
    policy = root / 'settings.json'
    staged = {path: _identity(path.lstat()) for path in (profile, hosts, policy)}
    identities = dict(zip(sources, expected, strict=True)) | staged
    mounts = {
        cli: ('/bin/session',),
        bus: ('/run/session/bus',),
        resolver: ('/etc/resolv.conf',),
        bundle: ('/etc/ssl/cert.pem', '/etc/ssl/certs/ca-certificates.crt'),
        profile: (_PROFILE,),
        hosts: ('/etc/hosts',),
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


def _sealed(stack: ExitStack, data: bytes) -> int:
    fd = os.memfd_create('crossreview', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    with os.fdopen(fd, 'wb', closefd=False) as stream:
        stream.write(data)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _sealed_project(stack: ExitStack, package: Package) -> tuple[int, ...]:
    # The validated Bubblewrap accepts 9,000 arguments including --args data.
    # Each file uses three. Reserve 150 for the rest of the launch command.
    if len(package.files) > 2950:
        raise Blocked('personal_project_too_large')
    verify_package(package)
    fds = []
    arguments = []
    for name, data in package.files.items():
        fd = _sealed(stack, data)
        fds.append(fd)
        arguments.extend((b'--file', str(fd).encode(), b'/project/' + name.encode()))
    # Keep screened paths out of the host argv and create all directories inside
    # Bubblewrap's private tmpfs. The CLI starts only after its read-only remount.
    fds.append(_sealed(stack, b''.join(arg + b'\0' for arg in arguments)))
    return tuple(fds)


@dataclass(frozen=True)
class LaunchAuthorization:
    """Full dispatch authorization and a final bounded grant/cancellation check."""
    authorize: Callable[[], bool]
    current: Callable[[], bool]
    on_launch: Callable[[], None] | None = None

    def __call__(self, *, final: bool = False) -> bool:
        if not (self.current if final else self.authorize)():
            return False
        if self.on_launch:
            self.on_launch()
        return True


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
                try:
                    fds, staged = _personal_mounts(stack, personal, expected, root)
                    project = _sealed_project(stack, package)
                    command = _command(_BWRAP, root, binary, args, personal_fds=fds, project_args=project[-1])
                    if len(command) + 3 * len(package.files) > 9000:
                        raise Blocked('personal_project_too_large')
                    pass_fds = (*fds.values(), *project)
                except OSError as exc:
                    raise Blocked('staging_failed') from exc

                def check_staged():
                    if any(_identity(path.lstat()) != identity for path, identity in staged.items()):
                        raise Blocked('personal_runtime_changed')

                check_staged()
                launch = authorized if isinstance(authorized, LaunchAuthorization) else LaunchAuthorization(
                    authorized, authorized)
                if not launch.authorize():
                    raise Blocked('authorization_withdrawn')
                _check_profile_mounts(root)
                if personal.inspect() != expected:
                    raise Blocked('personal_runtime_changed')
                check_staged()
                if not launch(final=True):
                    raise Blocked('authorization_withdrawn')
                session = _start(command, root, pass_fds=pass_fds)
            else:
                materialize(package, root / 'project')
                command = _command(_BWRAP, root, binary, args, readonly_mounts)
                if not authorized():
                    raise Blocked('authorization_withdrawn')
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
