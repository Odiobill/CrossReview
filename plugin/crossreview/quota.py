"""Bounded account quota diagnostics for agy usage --json."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time


_LIMIT = 1024 * 1024
_TIMEOUT = 30


@dataclass(frozen=True)
class Window:
    remaining_fraction: float | None
    reset_time: datetime | None


@dataclass(frozen=True)
class Allowance:
    five_hour: Window | None
    weekly: Window | None


@dataclass(frozen=True)
class AccountQuota:
    gemini: Allowance
    claude_gpt: Allowance


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError('invalid JSON number')


def _decimal(token):
    try:
        value = Decimal(token)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def _fraction(value):
    if type(value) not in (int, Decimal) or not 0 <= value <= 1:
        return None
    rounded = float(value)
    return None if rounded == 0 and value != 0 else rounded


def _reset(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', value):
        return None
    try:
        instant = datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return None if instant == datetime(1970, 1, 1, tzinfo=timezone.utc) else instant


def parse_usage(stdout: str) -> AccountQuota | None:
    """Return sanitized windows, or None when no usable observation exists."""
    if not isinstance(stdout, str) or len(stdout) > _LIMIT:
        return None
    try:
        envelope = json.loads(stdout, object_pairs_hook=_unique_object, parse_constant=_invalid_constant,
                              parse_float=_decimal)
    except (ValueError, RecursionError):
        return None
    if not isinstance(envelope, dict) or envelope.get('status') != 'SUCCESS':
        return None
    command = envelope.get('command')
    if not isinstance(command, dict) or command.get('name') != 'usage':
        return None
    data = command.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('groups'), list):
        return None

    windows = {}
    labels = {'gemini': 'gemini', 'claude and gpt': '3p'}
    for group in data['groups']:
        if not isinstance(group, dict) or not isinstance(group.get('buckets'), list):
            continue
        label = group.get('name')
        group_family = None
        if isinstance(label, str):
            normalized = ' '.join(label.casefold().split())
            group_family = labels.get(normalized.removesuffix(' models'))
        for bucket in group['buckets']:
            if not isinstance(bucket, dict) or not isinstance(bucket.get('id'), str):
                continue
            family, _, suffix = bucket['id'].partition('-')
            period = bucket.get('window')
            if family not in ('gemini', '3p') or not suffix or period not in ('weekly', '5h'):
                continue
            if group_family is not None and group_family != family:
                continue
            key = family, period
            if key in windows:
                windows[key] = None
                continue
            fraction = _fraction(bucket.get('remaining_fraction'))
            reset = _reset(bucket.get('reset_time'))
            windows[key] = Window(fraction, reset) if fraction is not None or reset is not None else None
    if not any(windows.values()):
        return None

    def allowance(family):
        return Allowance(windows.get((family, '5h')), windows.get((family, 'weekly')))

    return AccountQuota(allowance('gemini'), allowance('3p'))


def _in_repository(path: Path) -> bool:
    return any(os.path.lexists(parent / '.git') for parent in (path, *path.parents))


def _executable() -> Path | None:
    directories = (Path('/usr/bin'), Path('/usr/local/bin'), Path.home() / '.local/bin')
    found = shutil.which('agy')
    if not found:
        return None
    path = Path(found)
    if not path.is_absolute() or path.name != 'agy' or path.parent not in directories:
        return None
    target = path.resolve(strict=True)
    if target.parent not in directories or _in_repository(target.parent) or _in_repository(path.parent):
        return None
    return target


def _unavailable(reason: str) -> dict:
    return {'state': 'unavailable', 'reason': reason}


def _observe(executable: Path, cwd: str, cancel: threading.Event) -> dict:
    env = {key: os.environ[key] for key in ('HOME', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'LANG')
           if key in os.environ}
    env.update(PATH='/usr/bin:/bin', AGY_CLI_DISABLE_AUTO_UPDATE='1')
    deadline = time.monotonic() + _TIMEOUT
    if cancel.is_set():
        return _unavailable('quota_cancelled')
    with subprocess.Popen([executable, 'usage', '--json'], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            output = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    if cancel.is_set():
                        return _unavailable('quota_cancelled')
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return _unavailable('quota_timeout')
                    if not selector.get_map() and process.poll() is not None:
                        break
                    if selector.select(min(remaining, 0.1)):
                        chunk = os.read(process.stdout.fileno(), min(65536, _LIMIT + 1 - len(output)))
                        if not chunk:
                            selector.unregister(process.stdout)
                        elif len(chunk) + len(output) > _LIMIT:
                            return _unavailable('quota_output_too_large')
                        else:
                            output.extend(chunk)
        finally:
            # An unreaped leader reserves the group ID even when only
            # descendants still hold stdout. After reap the ID can be reused.
            if process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        if process.returncode:
            return _unavailable('quota_command_failed')
    try:
        observation = parse_usage(output.decode('utf-8'))
    except UnicodeDecodeError:
        observation = None
    if observation is None:
        return _unavailable('quota_invalid_output')

    def window(value: Window | None):
        if value is None:
            return None
        return dict(remaining_percent=None if value.remaining_fraction is None else value.remaining_fraction * 100,
                    reset_time=value.reset_time.isoformat() if value.reset_time else None)

    def allowance(value: Allowance):
        return dict(five_hour=window(value.five_hour), weekly=window(value.weekly))

    return dict(state='available', checked_at=datetime.now(timezone.utc).isoformat(),
                gemini=allowance(observation.gemini), claude_gpt=allowance(observation.claude_gpt))


def read_quota(cancel: threading.Event) -> dict:
    """Read one account observation after the caller has verified permission."""
    try:
        executable = _executable()
        if executable is None:
            return _unavailable('quota_cli_unavailable')
        parent = next((p for p in (Path('/var/tmp'), Path('/tmp'))
                       if p.is_dir() and not _in_repository(p.resolve())), None)
        if parent is None:
            return _unavailable('quota_command_failed')
        with tempfile.TemporaryDirectory(prefix='crossreview-quota-', dir=parent) as cwd:
            os.chmod(cwd, 0o500)
            return _observe(executable, cwd, cancel)
    except (OSError, RuntimeError):
        return _unavailable('quota_command_failed')
