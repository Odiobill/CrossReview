"""Native personal sessions and the separate, offline anonymous diagnostic."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
from typing import BinaryIO

from .contracts import Blocked
from .native_guard import terminate_group
from .provider import MODEL, diagnostic_binary, installed_header, settings


@dataclass(frozen=True)
class _PersonalRuntime:
    """Candidate bound to the trusted native installation."""
    binary: Path

    @classmethod
    def discover(cls):
        if sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not Path('/proc/self/fd').is_dir():
            raise Blocked('unsupported_platform')
        cli = shutil.which('agy')
        if not cli:
            raise Blocked('provider_unavailable')
        binary = diagnostic_binary(cli)
        if binary is None:
            raise Blocked('untrusted_installation')
        return cls(binary)

    def inspect(self) -> tuple[int, int, int]:
        try:
            info = self.binary.stat()
        except FileNotFoundError as exc:
            raise Blocked('provider_unavailable') from exc
        identity = info.st_dev, info.st_ino, info.st_ctime_ns
        if self.discover() != self:
            raise Blocked('personal_runtime_changed')
        current = self.binary.stat()
        if (current.st_dev, current.st_ino, current.st_ctime_ns) != identity:
            raise Blocked('personal_runtime_changed')
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise Blocked('untrusted_installation')
        return identity

    @contextmanager
    def pinned(self, expected: tuple[int, int, int]):
        fd = os.open(self.binary, os.O_PATH | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino, info.st_ctime_ns) != expected:
                raise Blocked('personal_runtime_changed')
            yield fd
        finally:
            os.close(fd)


@dataclass
class SessionProcess:
    process: subprocess.Popen
    root: Path
    stdin: BinaryIO
    stdout: BinaryIO
    _drain: threading.Thread
    _control: socket.socket | None

    @property
    def exit_status(self) -> int | None:
        return self.process.poll()

    def shutdown(self) -> None:
        _stop(self.process, self._control)
        self.stdin.close()
        self.stdout.close()
        self._drain.join(timeout=1)


def _stop(process: subprocess.Popen, control: socket.socket | None) -> None:
    if control is None:
        terminate_group(process)
    else:
        control.close()
        process.wait(timeout=3)


def _start(command: list[str], root: Path, *, binary_fd: int | None = None) -> SessionProcess:
    native = binary_fd is not None
    env = dict(os.environ, AGY_CLI_DISABLE_AUTO_UPDATE='1', PWD=str(root)) if native else {}
    failure = 'provider_startup_failed' if native else 'confinement_startup_failed'
    control = None
    try:
        if native:
            control, guard = socket.socketpair()
            command = [sys.executable, '-ISB', str(Path(__file__).with_name('native_guard.py')),
                       str(guard.fileno()), str(binary_fd), *command]
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, start_new_session=True, env=env,
                                       cwd=root if native else None,
                                       pass_fds=(guard.fileno(), binary_fd) if native else ())
        finally:
            if native:
                guard.close()
    except OSError as exc:
        if control:
            control.close()
        raise Blocked(failure) from exc

    def discard() -> None:
        with process.stderr as stream:
            while stream.read(4096):
                pass

    try:
        if control:
            control.settimeout(3)
            if control.recv(1) != b'1':
                raise Blocked(failure)
        drain = threading.Thread(target=discard, daemon=True)
        session = SessionProcess(process, root, process.stdin, process.stdout, drain, control)
        drain.start()
        return session
    except BaseException as exc:
        # No session has reached the caller's shutdown handler yet.
        with process.stdin, process.stdout, process.stderr:
            _stop(process, control)
        if isinstance(exc, (OSError, RuntimeError)):
            raise Blocked(failure) from exc
        raise


@dataclass(frozen=True)
class LaunchAuthorization:
    """Full dispatch authorization and a final bounded grant/cancellation check."""
    authorize: Callable[[], bool]
    current: Callable[[], bool]
    on_launch: Callable[[], None] | None = None

    def __call__(self) -> bool:
        return self.authorize() and self.confirm()

    def confirm(self) -> bool:
        if not self.current():
            return False
        if self.on_launch:
            self.on_launch()
        return True


def _provider_arguments() -> list[str]:
    return ['--settings', json.dumps(settings()), '--model', MODEL, 'acp']


_BWRAP = '/usr/bin/bwrap'


def _command(binary: Path, args: list[str]) -> list[str]:
    """The diagnostic receives an empty project and no host profile or network."""
    command = [_BWRAP, '--unshare-all', '--die-with-parent', '--new-session',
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
    return command + ['--ro-bind', str(binary), '/bin/session',
                      '--tmpfs', '/project', '--remount-ro', '/project', '--chdir', '/project',
                      '--', '/bin/session', *args]


def _has_bubblewrap() -> bool:
    return shutil.which('bwrap') == _BWRAP and installed_header(Path(_BWRAP)).startswith(b'\x7fELF')


def confinement_status() -> str:
    """Anonymous diagnostic, with no source, account, network or retained stderr."""
    try:
        if not _has_bubblewrap():
            return 'bubblewrap_unavailable'
        session = _start(_command(Path('/usr/bin/true'), []), Path('/project'))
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
def _confined(binary: Path, args: list[str], *, check: ConfinementCheck | None = None):
    if check is None:
        check = ConfinementCheck()
    elif type(check) is not ConfinementCheck:
        raise Blocked('invalid_confinement_check')
    check.consume()
    session = _start(_command(binary, args), Path('/project'))
    try:
        yield session
    finally:
        session.shutdown()
