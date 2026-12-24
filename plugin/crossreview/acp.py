"""Perform one bounded ACP review through a stdio session."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import select
import subprocess
from threading import Lock
import time

from . import isolation
from .contracts import Blocked, Json
from .isolation import SessionProcess
from .provider import (MODEL, PERSONAL_VERSION, Destination, ProviderStatus, diagnostic_binary,
                       personal_destination, personal_status, require_ready)
from .screen import Package

MAX_FRAME = 40 * 1024 * 1024
MAX_REPLY = 1024 * 1024
MAX_PERMISSION = 4096
MAX_EDIT_PERMISSION = 16384
AskPermission = Callable[[str, float, Callable[[], bool]], str]


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    status: str
    permission_reasons: tuple[str, ...] = ()


def _unique_object(pairs: list[tuple]) -> Json:
    result = {}
    for key, value in pairs:
        if key in result:
            raise Blocked('acp_malformed')
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise Blocked('acp_malformed')


class _Transport:
    def __init__(self, process: SessionProcess, deadline: float):
        self.input = process.stdin.fileno()
        self.output = process.stdout.fileno()
        self.deadline = deadline
        self.buffer = bytearray()
        os.set_blocking(self.input, False)
        os.set_blocking(self.output, False)

    def remaining(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Blocked('acp_timeout')
        return remaining

    def _wait(self, fd: int, events: int) -> None:
        poller = select.poll()
        poller.register(fd, events)
        if not poller.poll(math.ceil(self.remaining() * 1000)):
            raise Blocked('acp_timeout')

    def send(self, message: Json, *, before_write: Callable[[], None] | None = None) -> None:
        data = memoryview((json.dumps({'jsonrpc': '2.0', **message}) + '\n').encode())
        if len(data) > MAX_FRAME:
            raise Blocked('acp_oversized')
        try:
            first = True
            while data:
                self._wait(self.input, select.POLLOUT)
                if before_write and (first or len(data) == 1):
                    before_write()
                # After a short write, hold the frame delimiter for a final
                # authorization check without rescanning for every pipe chunk.
                chunk = data[:-1] if before_write and not first and len(data) > 1 else data
                try:
                    data = data[os.write(self.input, chunk):]
                    first = False
                except BlockingIOError:
                    continue
        except OSError as exc:
            raise Blocked('acp_transport_failed') from exc

    def frame_ready(self, *, wait: bool) -> bool:
        try:
            while True:
                self.remaining()
                if b'\n' in self.buffer:
                    return True
                if len(self.buffer) >= MAX_FRAME:
                    raise Blocked('acp_oversized')
                if wait or self.buffer:
                    self._wait(self.output, select.POLLIN)
                try:
                    chunk = os.read(self.output, 65536)
                except BlockingIOError:
                    if wait or self.buffer:
                        continue
                    return False
                if not chunk:
                    raise Blocked('acp_incomplete')
                self.buffer.extend(chunk)
        except OSError as exc:
            raise Blocked('acp_malformed') from exc

    def receive(self) -> Json:
        self.frame_ready(wait=True)
        newline = self.buffer.index(b'\n')
        if newline + 1 > MAX_FRAME:
            raise Blocked('acp_oversized')
        frame = bytes(self.buffer[:newline])
        del self.buffer[:newline + 1]
        try:
            message = json.loads(frame, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        except (ValueError, UnicodeError) as exc:
            raise Blocked('acp_malformed') from exc
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
            raise Blocked('acp_malformed')
        return message


def _authorization(authorized: Callable[[], bool]) -> None:
    if not authorized():
        raise Blocked('authorization_withdrawn')


def _result(message: Json, request_id: int, *, personal: bool) -> Json:
    if (type(message.get('id')) is not int or message['id'] != request_id
            or 'method' in message or 'error' in message
            or not isinstance(message.get('result'), dict)):
        raise Blocked('acp_invalid_result')
    if personal:
        _personal_evidence(message)
        _personal_evidence(message['result'], initialize=request_id == 1)
    return message['result']


def _merge_call(calls: dict[str, Json], update: Json) -> Json:
    call_id = update.get('toolCallId')
    if not isinstance(call_id, str) or not call_id.strip():
        raise Blocked('acp_malformed')
    # Native progress may refine any of these fields. Keep only display data.
    call = calls.pop(call_id, {})
    if update.get('sessionUpdate') == 'tool_call':
        call.clear()
    for key in ('title', 'kind', 'rawInput', 'locations', 'content'):
        if key in update:
            call[key] = update[key]
    return call


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _has_input_text(raw: object) -> bool:
    pending = [raw]
    while pending:
        value = pending.pop()
        if _nonblank(value):
            return True
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def _display_budget(value: object, remaining: int, depth: int = 0) -> int:
    # Lower bound before JSON escaping, which can expand a single large string.
    remaining -= 2 * depth + 1
    if isinstance(value, str):
        return remaining - len(value)
    if isinstance(value, (dict, list)):
        for item in value:
            if remaining < 0:
                break
            if isinstance(value, dict):
                remaining -= len(item)
                item = value[item]
            remaining = _display_budget(item, remaining, depth + 1)
    return remaining


def _is_diff(item: object) -> bool:
    return (isinstance(item, dict) and item.get('type') == 'diff'
            and _nonblank(item.get('path')) and isinstance(item.get('newText'), str)
            and (item.get('oldText') is None or isinstance(item['oldText'], str)))


def _share_edit_text(call: Json, content: list) -> Json:
    # Only use simple field names so references cannot be confused with nested paths.
    raw = call.get('rawInput')
    if not isinstance(raw, dict):
        return call
    # Reserve room for the identicalFields label and reference syntax. A short
    # literal is clearer and must never be replaced by a longer reference.
    fields = {text: key for key, text in raw.items()
              if isinstance(text, str) and key.isascii() and key.isidentifier()
              and len(json.dumps(text)) > len(key) + 80}
    matches = {}
    shown = content.copy()
    for index, item in enumerate(content):
        if _is_diff(item) and (key := fields.get(item['newText'])):
            matches[f'content[{index}].newText'] = f'rawInput.{key}'
            shown[index] = item.copy()
            del shown[index]['newText']
    return dict(call, content=shown, identicalFields=matches) if matches else call


def _format_permission(call: Json, remaining: int) -> str | None:
    parts = []
    for part in json.JSONEncoder(indent=2, allow_nan=False).iterencode(call):
        remaining -= len(part)
        if remaining < 0:
            return None
        parts.append(part)
    return ''.join(parts)


def _render_permission(call: Json) -> tuple[str | None, str | None]:
    # Bound traversal and escaping even before checking for a repeated file body.
    if _display_budget(call, 2 * MAX_EDIT_PERMISSION) < 0:
        return None, 'permission_details_too_large'
    title = call.get('title')
    locations = call.get('locations') or []
    if (title is not None and not _nonblank(title)
            or not isinstance(locations, list)
            or any(not isinstance(loc, dict) or not _nonblank(loc.get('path')) for loc in locations)):
        return None, 'permission_details_invalid'
    if not (title or _has_input_text(call.get('rawInput'))):
        return None, 'permission_details_invalid'
    # Keep every action detail visible. Do not elicit on truncated commands or edits.
    try:
        details = _format_permission(call, MAX_PERMISSION)
        if details is None:
            content = call.get('content')
            content = content if isinstance(content, list) else []
            if call.get('kind') == 'edit' or any(map(_is_diff, content)):
                details = _format_permission(_share_edit_text(call, content), MAX_EDIT_PERMISSION)
    except ValueError:
        return None, 'permission_details_invalid'
    return (details, None) if details else (None, 'permission_details_too_large')


def _once_option(options: object) -> tuple[str | None, str | None]:
    if options is None:
        return None, 'permission_option_missing'
    if not isinstance(options, list):
        return None, 'permission_options_invalid'
    ids = set()
    choice = None
    for option in options:
        if not isinstance(option, dict):
            return None, 'permission_options_invalid'
        kind = option.get('kind')
        ident = option.get('optionId')
        if (kind not in ('allow_once', 'allow_always', 'reject_once', 'reject_always')
                or not _nonblank(ident)
                or 'name' in option and not _nonblank(option['name'])):
            return None, 'permission_options_invalid'
        if ident in ids or (kind == 'allow_once' and choice is not None):
            return None, 'permission_option_ambiguous'
        ids.add(ident)
        if kind == 'allow_once':
            choice = ident
    return (choice, None) if choice else (None, 'permission_option_missing')


# Only local codes cross the protocol boundary. A client decline need not
# indicate that a human saw the form.
_PERMISSION_REASONS = {
    'form_unavailable': 'permission_form_unavailable',
    'noninteractive': 'permission_noninteractive',
    'form_error': 'permission_form_error',
    'decline': 'permission_declined',
    'cancel': 'permission_cancelled',
    'timeout': 'permission_timeout',
}


def _permission(transport: _Transport, message: Json, calls: dict[str, Json],
                ask: AskPermission | None, authorized: Callable[[], bool], current: Callable[[], bool],
                reasons: dict[str, None]) -> None:
    params = message['params']
    if not isinstance(params.get('toolCall'), dict) or 'result' in message or 'error' in message:
        raise Blocked('acp_malformed')
    call = _merge_call(calls, params['toolCall'])
    option, reason = _once_option(params.get('options'))
    outcome = {'outcome': 'cancelled'}

    def check():
        _authorization(authorized)
        transport.remaining()

    if option:
        details, reason = _render_permission(call)
        if details:
            check()
            answer = ask(details, transport.deadline, current) if ask else 'form_unavailable'
            if answer == 'accept':
                outcome = {'outcome': 'selected', 'optionId': option}
            else:
                reason = _PERMISSION_REASONS.get(answer, 'permission_invalid_response')
    if reason:
        reasons[reason] = None
    transport.send({'id': message['id'], 'result': {'outcome': outcome}}, before_write=check)


def _require_protocol_version(result: Json) -> None:
    if type(result.get('protocolVersion')) is not int or result['protocolVersion'] != 1:
        raise Blocked('acp_protocol_version')


def _agent_version(result: Json) -> str:
    info = result.get('agentInfo')
    if not isinstance(info, dict) or info.get('name') != 'Antigravity ACP Server':
        raise Blocked('agent_identity_unverified')
    version = info.get('version')
    if not isinstance(version, str) or not re.fullmatch(r'\d{1,5}\.\d{1,5}\.\d{1,5}(?:-\d{1,5})?', version, re.ASCII):
        raise Blocked('version_unverified')
    return version


def _personal_evidence(result: Json, *, initialize: bool = False) -> None:
    if initialize and 'agentInfo' not in result:
        raise Blocked('agent_identity_unverified')
    # Absence is unknown. A request to disable fallback is never billing evidence.
    # Follow known metadata containers only. Never interpret message text or tool data.
    pending = [result]
    while pending:
        source = pending.pop()
        for key in ('settings', '_meta', 'models', 'modes', 'agentInfo'):
            child = source.get(key)
            if isinstance(child, dict):
                pending.append(child)
        if 'agentInfo' in source and _agent_version(source) != PERSONAL_VERSION:
            raise Blocked('unsupported_version')
        if 'useG1Credits' in source and source['useG1Credits'] is not False:
            raise Blocked('credit_overages_enabled')
        if source.get('currentModelId', MODEL) != MODEL or source.get('thought_level', 'high') != 'high':
            raise Blocked('acp_model_mismatch')
        if source.get('currentModeId', 'default') != 'default':
            raise Blocked('acp_mode_mismatch')
        if 'configOptions' in source:
            _config_selection(source['configOptions'], MODEL)


@contextmanager
def _anonymous(binary: Path, timeout_s: float, check: isolation.ConfinementCheck | None = None):
    """Initialize an empty, offline ACP view shared with operator preflight."""
    deadline = time.monotonic() + min(timeout_s, 10)
    args = isolation._provider_arguments() + ['--disable-telemetry']
    with isolation._confined(binary, args, check=check) as child:
        transport = _Transport(child, deadline)
        transport.send({'id': 1, 'method': 'initialize', 'params': {'protocolVersion': 1,
                        'clientCapabilities': {}}})
        result = _result(transport.receive(), 1, personal=False)
        _require_protocol_version(result)
        version = _agent_version(result)
        transport.remaining()
        yield transport, child.root, version


def doctor_version(cli: str | None, confinement: isolation.ConfinementCheck) -> tuple[str | None, Json]:
    if not cli:
        return None, dict(state='unavailable', reason='provider_unavailable')
    if confinement.status != 'ready':
        return None, dict(state='unavailable', reason=confinement.status)
    try:
        binary = diagnostic_binary(cli)
        if binary is None:
            return None, dict(state='unsupported', reason='untrusted_installation')
        with _anonymous(binary, 2, confinement) as (_, _, version):
            return version, dict(state='verified')
    except Blocked as error:
        return None, dict(state='failed', reason=error.code)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        return None, dict(state='failed', reason='version_check_failed')


def _config_selection(options: object, model: str) -> set[str]:
    if not isinstance(options, list):
        raise Blocked('acp_mode_mismatch')
    values = {'mode': ('default',), 'model': (model, model.removesuffix('-high')),
              'thought_level': ('high',)}
    ids = set()
    fields = set()
    for option in options:
        if not isinstance(option, dict) or not isinstance(option.get('id'), str) or not option['id']:
            raise Blocked('acp_mode_mismatch')
        option_id = option['id']
        category = option.get('category')
        if 'category' in option and not isinstance(category, str):
            raise Blocked('acp_model_mismatch')
        if 'useG1Credits' in (option_id, category) and option.get('currentValue') is not False:
            raise Blocked('credit_overages_enabled')
        roles = {key for key in (option_id, category) if key in values}
        if len(roles) > 1:
            raise Blocked('acp_model_mismatch')
        if roles:
            role = roles.pop()
            if role in fields or option.get('currentValue') not in values[role]:
                raise Blocked('acp_mode_mismatch' if role == 'mode' else 'acp_model_mismatch')
            fields.add(role)
        if option_id in ids:
            raise Blocked('acp_mode_mismatch')
        ids.add(option_id)
    # ACP's default-mode check requires the literal option ID.
    if 'mode' not in ids:
        fields.discard('mode')
    return fields


def _validate_usage(update: Json, *, personal: bool) -> None:
    for key in ('size', 'used'):
        value = update.get(key)
        if type(value) is not int or not 0 <= value < 2**64:
            raise Blocked('acp_malformed')
    cost = update.get('cost')
    if cost is None:
        return
    if not isinstance(cost, dict) or not isinstance(cost.get('currency'), str):
        raise Blocked('acp_malformed')
    amount = cost.get('amount')
    if type(amount) is not int and not (type(amount) is float and math.isfinite(amount)):
        raise Blocked('acp_malformed')
    if personal:
        _personal_evidence(cost)


def _session_selection(session: Json, model: str) -> set[str]:
    fields = _config_selection(session.get('configOptions', []), model)
    legacy_mode = 'modes' in session
    if legacy_mode:
        modes = session['modes']
        if not isinstance(modes, dict) or modes.get('currentModeId') != 'default':
            raise Blocked('acp_mode_mismatch')
    if not ('mode' in fields or legacy_mode):
        raise Blocked('acp_mode_mismatch')
    return fields


class InterruptedTurn(Blocked):
    def __init__(self, code: str, permission_reasons: tuple[str, ...]):
        super().__init__(code)
        self.permission_reasons = permission_reasons


def run_turn(process: SessionProcess, destination: Destination, package: Package,
             authorized: Callable[[], bool], mark_submitted: Callable[[], bool],
             timeout_s: float = 300, *, heartbeat: Callable[[], bool] | None = None,
             ask_permission: AskPermission | None = None,
             on_sent: Callable[[], None] | None = None) -> Reply:
    transport = _Transport(process, time.monotonic() + min(timeout_s, 300))
    _authorization(authorized)
    transport.send({'id': 1, 'method': 'initialize', 'params': {'protocolVersion': 1,
                    'clientCapabilities': {}}})
    personal = destination.account_key is None
    if personal and destination != personal_destination():
        raise Blocked('provider_not_ready')
    initialized = _result(transport.receive(), 1, personal=personal)
    _require_protocol_version(initialized)
    transport.send({'id': 2, 'method': 'session/new', 'params': {'cwd': str(process.root),
                                                                'mcpServers': []}})
    session = _result(transport.receive(), 2, personal=personal)
    session_id = session.get('sessionId')
    models = session.get('models')
    if not isinstance(session_id, str) or not session_id:
        raise Blocked('acp_invalid_session')
    if not isinstance(models, dict) or models.get('currentModelId') != destination.model:
        raise Blocked('acp_model_mismatch')
    session_model = models['currentModelId']
    selection = _session_selection(session, session_model)
    try:
        prompt = package.prompt.decode('utf-8')
    except UnicodeError as exc:
        raise Blocked('acp_malformed') from exc

    def check_pending() -> None:
        # Finish any pending frame within the turn deadline before authorizing a write.
        while transport.frame_ready(wait=False):
            message = transport.receive()
            params = message.get('params')
            if (message.get('method') != 'session/update' or 'id' in message
                    or 'error' in message or 'result' in message or not isinstance(params, dict)
                    or params.get('sessionId') != session_id or not isinstance(params.get('update'), dict)):
                raise Blocked('acp_malformed')
            update = params['update']
            for source in (message, params, update):
                _personal_evidence(source)
            if update.get('sessionUpdate') == 'usage_update':
                _validate_usage(update, personal=True)
            elif (update.get('sessionUpdate') != 'available_commands_update'
                  or not isinstance(update.get('availableCommands'), list)):
                raise Blocked('acp_malformed')
            _authorization(authorized)

    def before_prompt() -> None:
        check_pending()
        _authorization(authorized)
        # Revalidation itself may take time. Drain new compatibility evidence.
        check_pending()
        transport.remaining()

    _authorization(authorized)
    if personal:
        check_pending()
    if not mark_submitted():
        raise Blocked('submission_failed')
    _authorization(authorized)
    transport.send({'id': 3, 'method': 'session/prompt', 'params': {'sessionId': session_id,
                    'prompt': [{'type': 'text', 'text': prompt}]}},
                   before_write=before_prompt if personal else None)
    if on_sent:
        on_sent()
    # Keep one entry per fixed code, independent of the number of requests.
    reasons: dict[str, None] = {}
    try:
        return _read_reply(transport, session_id, session_model, selection, personal,
                           authorized, heartbeat or authorized, ask_permission, reasons)
    except Blocked as error:
        if reasons and error.code in ('acp_incomplete', 'acp_timeout', 'acp_transport_failed'):
            raise InterruptedTurn(error.code, tuple(reasons)) from error
        raise


def _read_reply(transport: _Transport, session_id: str, session_model: str, selection: set[str], personal: bool,
                authorized: Callable[[], bool], current: Callable[[], bool], ask_permission: AskPermission | None,
                reasons: dict[str, None]) -> Reply:
    chunks = []
    size = 0
    calls: dict[str, Json] = {}
    request_ids: set[int | str] = set()
    while True:
        message = transport.receive()
        _authorization(current)
        method = message.get('method')
        if method is None:
            result = _result(message, 3, personal=personal)
            if result.get('stopReason') != 'end_turn' or not ''.join(chunks).strip():
                raise Blocked('acp_incomplete')
            return Reply(''.join(chunks), session_model, 'end_turn', tuple(reasons))
        params = message.get('params')
        if not isinstance(params, dict) or params.get('sessionId') != session_id:
            raise Blocked('acp_invalid_session')
        if personal:
            _personal_evidence(message)
            _personal_evidence(params)
        if 'id' in message:
            if method == 'session/update':
                raise Blocked('acp_malformed')
            request_id = message['id']
            if type(request_id) not in (str, int) or request_id in request_ids:
                raise Blocked('acp_malformed')
            request_ids.add(request_id)
            if method == 'session/request_permission':
                _permission(transport, message, calls, ask_permission, authorized, current, reasons)
            else:
                transport.send({'id': message['id'], 'error': {'code': -32601, 'message': 'Unsupported method'}})
            continue
        if method != 'session/update' or not isinstance(params.get('update'), dict):
            raise Blocked('acp_malformed')
        update = params['update']
        if personal:
            _personal_evidence(update)
        kind = update.get('sessionUpdate')
        if kind == 'usage_update':
            if 'error' in message or 'result' in message:
                raise Blocked('acp_malformed')
            _validate_usage(update, personal=personal)
        elif personal and kind == 'current_model_update':
            if update.get('currentModelId') != MODEL:
                raise Blocked('acp_model_mismatch')
        elif kind == 'current_mode_update':
            if update.get('currentModeId') != 'default':
                raise Blocked('acp_mode_mismatch')
        elif kind == 'config_option_update':
            replacement = _config_selection(update.get('configOptions'), session_model)
            if 'mode' not in replacement:
                raise Blocked('acp_mode_mismatch')
            if not selection <= replacement:
                raise Blocked('acp_model_mismatch')
            selection = replacement
        elif kind == 'agent_message_chunk':
            content = update.get('content')
            if not isinstance(content, dict) or content.get('type') != 'text' or not isinstance(content.get('text'), str):
                raise Blocked('acp_malformed')
            chunk = content['text']
            size += len(chunk.encode('utf-8'))
            if size > MAX_REPLY:
                raise Blocked('acp_oversized')
            chunks.append(chunk)
        elif kind in ('tool_call', 'tool_call_update'):
            progress = _merge_call(calls, update)
            if update.get('status') not in ('completed', 'failed'):
                calls[update['toolCallId']] = progress


class PersonalProvider:
    """Bind the first trusted installation for the life of this provider."""

    run_turn = staticmethod(run_turn)

    def __init__(self, candidate: isolation._PersonalRuntime | None = None):
        self._lock = Lock()
        self._candidate = candidate
        self._expected = None
        if candidate is not None:
            self.inspect_provider()

    def inspect_provider(self) -> ProviderStatus:
        try:
            with self._lock:
                candidate = self._candidate or isolation._PersonalRuntime.discover()
                identity = candidate.inspect()
                if self._expected is None:
                    self._candidate, self._expected = candidate, identity
                elif self._expected != identity:
                    return personal_status(('personal_runtime_changed',))
        except Blocked as error:
            return personal_status((error.code,))
        except (OSError, RuntimeError, ValueError):
            return personal_status(('unsafe_personal_runtime',))
        return personal_status()

    @contextmanager
    def launch(self, root: Path, destination: Destination, authorized: Callable[[], bool]):
        if require_ready(self.inspect_provider()) != destination or self._candidate is None:
            raise Blocked('provider_not_ready')
        command = [str(self._candidate.binary), *isolation._provider_arguments()]
        launch = authorized if isinstance(authorized, isolation.LaunchAuthorization) else (
            isolation.LaunchAuthorization(authorized, authorized))
        _authorization(launch.authorize)
        require_ready(self.inspect_provider())
        with self._candidate.pinned(self._expected) as binary_fd:
            _authorization(launch.confirm)
            process = isolation._start(command, root, binary_fd=binary_fd)
        try:
            yield process
        finally:
            process.shutdown()
