"""Screen only the material included in the assignment prompt."""

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import Mapping

from .contracts import Assignment, Blocked
from .snapshot import Snapshot
from .verdicts import rubric

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PACKAGE_BYTES = 32 * 1024 * 1024
MAX_PACKAGE_FILES = 10000
SECRET = re.compile(
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|'
    r'\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[A-Za-z0-9_-]{16,}|'
    r'(?:secret|password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret)'
    r'\s*["\']?\s*[:=]\s*["\']?[^\s"\',;]{8,}', re.IGNORECASE)


@dataclass(frozen=True)
class Package:
    prompt: bytes
    files: Mapping[str, bytes]
    digest: str


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def _text(data: bytes, limit: int = MAX_FILE_BYTES) -> str:
    if len(data) > limit:
        raise Blocked('disclosure_too_large')
    try:
        value = data.decode('utf-8')
    except UnicodeError as exc:
        raise Blocked('unsupported_disclosure') from exc
    if any(ord(char) < 32 and char not in '\t\r\n' for char in value):
        raise Blocked('unsupported_disclosure')
    if SECRET.search(value):
        raise Blocked('suspected_secret')
    return value


def _path(name: str) -> str | None:
    path = PurePosixPath(name)
    if (path.is_absolute() or not path.parts or str(path) != name or '\\' in name
            or any(part in ('..', '.') or part.lower() == '.git' for part in path.parts)
            or any(ord(char) < 32 for char in name)):
        raise Blocked('unsafe_disclosure_path')
    try:
        _text(name.encode('utf-8'))
    except UnicodeError as exc:
        raise Blocked('unsafe_disclosure_path') from exc
    parts = [part.lower() for part in path.parts]
    if parts[0] in {'.agents', '.agent', '_agents', '_agent', 'agents.md', 'gemini.md'}:
        return 'provider_customization'
    if any(part.startswith('.env') or part in {
        '.ssh', '.aws', '.gnupg', '.codex', '.netrc', '.npmrc', '.pypirc', 'credentials',
        'credentials.json', 'secrets', 'chat', 'chats', 'transcripts', 'logs',
        'id_rsa', 'id_ed25519', 'id_dsa', 'id_ecdsa', 'conversation.json',
        'chat_history.json', 'history.jsonl', 'secrets.json', 'secrets.yaml',
    } or part.endswith(('.pem', '.key', '.p12', '.pfx', '.log')) for part in parts):
        return 'sensitive_path'
    return None


def _required(mapping: Mapping[str, bytes]) -> dict[str, str]:
    result = {}
    for name, data in sorted(mapping.items()):
        if _path(name):
            raise Blocked('required_disclosure_excluded')
        result[name] = _text(data)
    return result


def _screen_strings(value: object) -> None:
    if isinstance(value, str):
        try:
            _text(value.encode('utf-8'))
        except UnicodeError as exc:
            raise Blocked('unsupported_disclosure') from exc
    elif isinstance(value, dict):
        for item in value.values():
            _screen_strings(item)
    elif isinstance(value, (tuple, list)):
        for item in value:
            _screen_strings(item)


def prepare(snapshot: Snapshot, job: Assignment) -> Package:
    if job != snapshot.job:
        raise Blocked('assignment_changed')
    if any(mode not in ('100644', '100755') for mode in
           (*snapshot.modes.values(), *snapshot.before_modes.values())):
        raise Blocked('unsupported_disclosure')
    changed = _required(snapshot.files)
    before = _required(snapshot.before)
    artifacts = _required(snapshot.artifacts)
    for name in set(changed) & set(artifacts):
        if changed[name] != artifacts[name]:
            raise Blocked('conflicting_material')
    details = asdict(job)
    _screen_strings(details)
    _text(_json(details))
    # Local assignment, routing and authorization identifiers do not leave the service.
    for name in ('worktree_id', 'run', 'gate', 'round', 'external_only', 'origin', 'base', 'head'):
        details.pop(name)
    diff = _text(snapshot.diff, MAX_PACKAGE_BYTES)
    metadata = _text(snapshot.commit_metadata, MAX_PACKAGE_BYTES)
    files = dict(snapshot.files)
    files.update(snapshot.artifacts)
    if len(files) > MAX_PACKAGE_FILES:
        raise Blocked('disclosure_too_large')
    prompt = _json({'assignment': details, 'base': snapshot.base, 'head': snapshot.head,
                    'commits': snapshot.commits, 'commit_metadata': metadata, 'diff': diff,
                    'before': before, 'files': changed, 'artifacts': artifacts, 'rubric': rubric(job)})
    _text(prompt, MAX_PACKAGE_BYTES)
    return Package(prompt, MappingProxyType(files), _hash(prompt))
