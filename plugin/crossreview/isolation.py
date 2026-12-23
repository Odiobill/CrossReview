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


_Identity = tuple[int, int, int | None]


@dataclass(frozen=True)
class _PersonalRuntime:
    """Candidate sources supplied internally. No real sign-in mapping is validated yet."""
    binary: Path
    profile: Path
    bus: Path

    def inspect(self) -> tuple[_Identity, ...]:
        if not _has_bubblewrap():
            raise Blocked('bubblewrap_unavailable')
        cli = shutil.which('agy')
        if not cli:
            raise Blocked('provider_unavailable')
        binary = diagnostic_binary(cli)
        if (binary is None or binary != self.binary or binary.stat().st_uid not in (0, os.getuid())
                or binary.stat().st_mode & 0o022):
            raise Blocked('untrusted_installation')
        home = Path.home()
        if (home not in self.profile.parents or home == Path('/')
                or self.bus.is_relative_to(self.profile) or binary.is_relative_to(self.profile)
                or self.profile.is_relative_to(self.bus.parent)
                or not self.bus.is_socket() or self.bus.stat().st_nlink != 1):
            raise Blocked('unsafe_personal_runtime')
        for path in (self.profile, self.bus):
            if (not path.is_absolute() or path.resolve(strict=True) != path
                    or path.stat().st_uid != os.getuid() or _in_repository(path)):
                raise Blocked('unsafe_personal_runtime')
        for directory in (self.profile, self.bus.parent):
            metadata = directory.stat()
            if (not directory.is_dir() or metadata.st_uid != os.getuid()
                    or metadata.st_mode & 0o077):
                raise Blocked('unsafe_personal_runtime')

        return tuple(_identity(path.stat()) for path in (binary, self.profile, self.bus))

    def check_profile(self, staging: Path | None = None) -> None:
        # Metadata only, at enrollment and launch, never on the heartbeat path.
        if staging and staging.resolve(strict=True).is_relative_to(self.profile):
            raise Blocked('unsafe_personal_runtime')
        _check_profile_mounts(self.profile)
        staged = staging.stat() if staging else None
        device = self.profile.stat().st_dev
        pending = [self.profile]
        while pending:
            for path in pending.pop().iterdir():
                entry = path.lstat()
                if (path.name == '.git' or entry.st_uid != os.getuid()
                        or entry.st_dev != device or (staged and os.path.samestat(entry, staged))):
                    raise Blocked('unsafe_personal_runtime')
                if stat.S_ISDIR(entry.st_mode):
                    pending.append(path)
                elif not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                    raise Blocked('unsafe_personal_runtime')


def _check_profile_mounts(profile: Path) -> None:
    # Bind mounts can hide a repository ancestor without changing st_dev.
    # Scan the namespace once per profile walk, never once per file or heartbeat.
    home = Path.home()
    root_seen = False
    try:
        with Path('/proc/self/mountinfo').open('rb') as mounts:
            for line in mounts:
                _, _, _, _, target, _ = line.split(b' ', 5)
                # Linux escapes whitespace and backslashes as octal bytes.
                target = re.sub(rb'\\([0-7]{3})', lambda m: bytes([int(m[1], 8)]), target)
                mount = Path(os.fsdecode(target))
                if not mount.is_absolute():
                    raise Blocked('unsafe_personal_runtime')
                if target == b'/':
                    root_seen = True
                if home in mount.parents and (mount.is_relative_to(profile) or profile.is_relative_to(mount)):
                    raise Blocked('unsafe_personal_runtime')
    except (OSError, ValueError) as exc:
        raise Blocked('unsafe_personal_runtime') from exc
    if not root_seen:
        raise Blocked('unsafe_personal_runtime')


def _identity(info: os.stat_result) -> _Identity:
    # The CLI may update its profile cache. Only the executable is immutable.
    return info.st_dev, info.st_ino, info.st_ctime_ns if stat.S_ISREG(info.st_mode) else None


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
             personal_fds: tuple[int, ...] = ()) -> list[str]:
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
        cli, profile, bus = map(str, personal_fds)
        command += ['--share-net', '--ro-bind-fd', cli, '/bin/session',
                    '--bind-fd', profile, '/home/session/profile',
                    '--ro-bind-fd', bus, '/run/session/bus',
                    '--setenv', 'DBUS_SESSION_BUS_ADDRESS', 'unix:path=/run/session/bus']
    else:
        command += ['--ro-bind', str(binary), '/bin/session']
    command += ['--ro-bind', str(root / 'project'), '/project',
                '--ro-bind', str(root / 'settings.json'), '/home/session/settings.json',
                '--chdir', '/project']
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
def _staging():
    with tempfile.TemporaryDirectory(prefix='crossreview-') as name:
        root = Path(name)
        try:
            (root / 'settings.json').write_text(json.dumps(settings()), encoding='utf-8')
            (root / 'settings.json').chmod(0o400)
            yield root
        finally:
            # materialize makes directories owner-read-only. Restore only our own view.
            for path in [root / 'project', *(root / 'project').rglob('*')]:
                if path.is_dir() and not path.is_symlink():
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


@contextmanager
def _confined(package: Package, binary: Path, args: list[str], authorized: Callable[[], bool],
              readonly_mounts: tuple[tuple[Path, str], ...] = (), *, check: ConfinementCheck | None = None,
              personal: _PersonalRuntime | None = None, expected: tuple[_Identity, ...] = ()):
    if check is None:
        check = ConfinementCheck()
    elif type(check) is not ConfinementCheck:
        raise Blocked('invalid_confinement_check')
    check.consume()
    with _staging() as root:
        with ExitStack() as stack:
            fds = []
            if personal:
                for source in (binary, personal.profile, personal.bus):
                    fd = os.open(source, os.O_PATH | os.O_NOFOLLOW)
                    stack.callback(os.close, fd)
                    fds.append(fd)
                if tuple(_identity(os.fstat(fd)) for fd in fds) != expected:
                    raise Blocked('personal_runtime_changed')
                personal.check_profile(root)
            materialize(package, root / 'project')
            command = _command(_BWRAP, root, binary, args, readonly_mounts, personal_fds=tuple(fds))
            if not authorized():
                raise Blocked('authorization_withdrawn')
            if personal:
                # Bind the checked objects, even if a pathname is replaced during startup.
                if personal.inspect() != expected:
                    raise Blocked('personal_runtime_changed')
                session = _start(command, root, pass_fds=tuple(fds))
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
