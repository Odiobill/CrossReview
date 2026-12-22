"""Private Linux views and bounded lifetime for confined sessions."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
from typing import BinaryIO

from .contracts import Blocked
from .provider import MODEL, Destination, inspect_provider, installed_header, require_ready, settings
from .screen import Package, materialize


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
             readonly_mounts: tuple[tuple[Path, str], ...] = ()) -> list[str]:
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
    command += ['--ro-bind', str(binary), '/bin/session',
                '--ro-bind', str(root / 'project'), '/project',
                '--ro-bind', str(root / 'settings.json'), '/home/session/settings.json',
                '--chdir', '/project']
    for source, target in readonly_mounts:
        command += ['--ro-bind', str(source), target]
    return command + ['--', '/bin/session', *args]


def _start(command: list[str], root: Path) -> SessionProcess:
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True, env={})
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


def confinement_status() -> str:
    """Anonymous diagnostic, with no source, account, network or retained stderr."""
    try:
        if shutil.which('bwrap') != _BWRAP or not installed_header(Path(_BWRAP)).startswith(b'\x7fELF'):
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
              readonly_mounts: tuple[tuple[Path, str], ...] = (), *, check: ConfinementCheck | None = None):
    if check is None:
        check = ConfinementCheck()
    elif type(check) is not ConfinementCheck:
        raise Blocked('invalid_confinement_check')
    check.consume()
    with _staging() as root:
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
