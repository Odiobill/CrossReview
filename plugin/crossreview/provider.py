"""Fail-closed prerequisites for the official Antigravity CLI."""

from collections.abc import Callable
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil

from .contracts import Blocked, Json
from .quota import _in_repository

PROVIDER = 'antigravity'
MODEL = 'gemini-4-neon-high'


PREVIEW_LIMIT = 'Live Antigravity reviews and delegation are blocked in this preview.'
CLI_UNAVAILABLE = 'The agy CLI is unavailable.'
_SYSTEM_CLI = Path('/usr/bin/agy')
_NATIVE_CLI = Path('/usr/lib/antigravity-cli/agy')
_WRAPPER = b'#!/bin/sh\nexport AGY_CLI_DISABLE_AUTO_UPDATE=1\nexec /usr/lib/antigravity-cli/agy "$@"\n'


def installed_header(path: Path) -> bytes:
    """Read only a bounded prefix at an allowlisted, unaliased install path."""
    if (not path.is_absolute() or path.resolve(strict=True) != path
            or not path.is_file() or not os.access(path, os.X_OK)
            or path.stat().st_nlink != 1 or _in_repository(path.parent)):
        return b''
    with path.open('rb') as stream:
        return stream.read(len(_WRAPPER) + 1)


def diagnostic_binary(cli: str) -> Path | None:
    """Only recognize the exact packaged shim. Never launch the shim itself."""
    path = Path(cli)
    if path not in (_SYSTEM_CLI, _NATIVE_CLI, Path('/usr/local/bin/agy'), Path.home() / '.local/bin/agy'):
        return None
    header = installed_header(path)
    if path == _SYSTEM_CLI and header == _WRAPPER:
        path = _NATIVE_CLI
        header = installed_header(path)
    return path if header.startswith(b'\x7fELF') else None


@dataclass(frozen=True)
class Destination:
    provider: str
    account_key: str
    model: str


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    account_key: str | None = field(repr=False)
    model: str | None
    version: str | None
    credits_protected: bool | None
    reasons: tuple[str, ...]


def settings() -> Json:
    """Return session-only settings for a disposable isolated CLI profile."""
    return {
        'useG1Credits': False,
        'agentMode': '',
        'allowNonWorkspaceAccess': False,
        'toolPermission': 'strict',
        'permissions': {'deny': ['command(*)', 'unsandboxed(*)', 'write_file(*)',
                                 'mcp(*)', 'read_url(*)', 'execute_url(*)', 'download_url(*)']},
    }


def inspect_provider(probe: Callable[[str], Json] | None = None) -> ProviderStatus:
    """Discover the CLI without authentication or a model call.

    The optional offline capability probe supplies recorded synthetic results.
    CLI 1.5.30 exposes no verified command for the stable account ID or
    effective credit setting, so production discovery cannot report readiness.
    """
    executable = shutil.which('agy')
    if executable is None:
        return ProviderStatus(PROVIDER, None, None, None, None, ('provider_unavailable',))
    if probe is None:
        return ProviderStatus(PROVIDER, None, None, None, None,
                              ('account_identity_unsupported', 'effective_credits_unsupported',
                               'model_unverified', 'version_unverified',
                               'provider_sign_in_isolation_unverified'))
    response = probe(executable)
    reasons = []
    account = response.get('account_key')
    if response.get('signed_in') is not True:
        reasons.append('sign_in_unverified')
        account = None
    if not isinstance(account, str) or not account.strip():
        account = None
        reasons.append('account_identity_unverified')
    model = MODEL if response.get('model') == MODEL else None
    if model is None:
        reasons.append('model_unverified')
    credits = response.get('useG1Credits')
    protected = not credits if type(credits) is bool else None
    if protected is not True:
        reasons.append('effective_credits_unverified' if protected is None else 'credit_overages_enabled')
    version = response.get('version')
    if not isinstance(version, str) or not re.fullmatch(r'\d+\.\d+\.\d+(?:-\d+)?', version):
        version = None
        reasons.append('version_unverified')
    return ProviderStatus(PROVIDER, account, model, version, protected, tuple(reasons))


class ProviderNotReady(Blocked):
    def __init__(self, reasons: tuple[str, ...]):
        super().__init__('provider_not_ready')
        self.reasons = reasons


def blockers(status: ProviderStatus) -> tuple[str, ...]:
    if status.reasons:
        return status.reasons
    if (status.provider != PROVIDER or not status.account_key or status.model != MODEL
            or status.credits_protected is not True or not status.version):
        return ('provider_not_ready',)
    return ()


def require_ready(status: ProviderStatus) -> Destination:
    if reasons := blockers(status):
        raise ProviderNotReady(reasons)
    return Destination(status.provider, status.account_key, status.model)


def readiness(reasons: tuple[str, ...], version_check: Json | None = None) -> Json:
    if not reasons:
        return dict(state='ready', summary='Provider checks passed. Assignments still require consent.')
    parts = [PREVIEW_LIMIT]
    if 'provider_unavailable' in reasons:
        parts.append(CLI_UNAVAILABLE)
    elif 'account_identity_unsupported' in reasons:
        parts.append('Account identity and paid credit protection checks are unsupported. '
                     'The requested model and sign-in isolation remain unverified.')
        state = (version_check or {}).get('state')
        parts.append({
            'verified': 'Doctor verified only the CLI version.',
            'failed': 'The CLI version check failed.',
            'unsupported': 'Doctor skipped the version check for an unsupported installation.',
            'unavailable': 'The local sandbox is unavailable for the version check.',
        }.get(state, 'The CLI version was not checked.'))
    parts.append('Local diagnostics and the optional vault still work. '
                 'Signing in again or refreshing quota cannot enable assignments.')
    return dict(state='blocked', summary=' '.join(parts))
