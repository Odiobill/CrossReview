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
PERSONAL_VERSION = '1.6.1'


PERSONAL_POLICY = ('Native access uses the full worktree, existing CLI profile and current CLI sign-in. CrossReview requests paid fallback off. '
                   'Account, session model and billing are unverified. Charges are possible.')
RUNTIME_GUIDANCE = {
    'provider_unavailable': 'The agy CLI is unavailable. Check the installation and PATH.',
    'untrusted_installation': 'Blocked unsafe or unrecognized agy installation. Check its path and permissions.',
    'unsafe_personal_runtime': 'Cannot inspect agy safely. Check the installation and permissions.',
    'personal_runtime_changed': 'The agy installation changed. Verify it and restart CrossReview.',
    'unsupported_platform': 'Native access requires Linux with pidfd support and /proc.',
    'unsupported_version': f'Assignments require agy {PERSONAL_VERSION}. The detected version is incompatible.',
}
_SYSTEM_CLI = Path('/usr/bin/agy')
_NATIVE_CLI = Path('/usr/lib/antigravity-cli/agy')
_WRAPPER = b'#!/bin/sh\nexport AGY_CLI_DISABLE_AUTO_UPDATE=1\nexec /usr/lib/antigravity-cli/agy "$@"\n'


def installed_header(path: Path) -> bytes:
    """Read only a bounded prefix at an allowlisted, unaliased install path."""
    if (not path.is_absolute() or path.resolve(strict=True) != path
            or not path.is_file() or not os.access(path, os.X_OK)
            or _in_repository(path.parent)):
        return b''
    info = path.stat()
    if info.st_nlink != 1 or info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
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
    account_key: str | None
    model: str


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    account_key: str | None = field(repr=False)
    model: str | None
    version: str | None
    credits_protected: bool | None
    reasons: tuple[str, ...]
    personal: bool = False


def personal_destination() -> Destination:
    return Destination(PROVIDER, None, MODEL)


def personal_status(reasons: tuple[str, ...] = ()) -> ProviderStatus:
    """Describe personal consent eligibility without asserting session evidence."""
    return ProviderStatus(PROVIDER, None, None, None, None, reasons, personal=True)


def settings() -> Json:
    """Request paid fallback off without changing native tool policy."""
    return {'useG1Credits': False}


def inspect_provider(probe: Callable[[str], Json] | None = None) -> ProviderStatus:
    """Legacy account probe for offline checks. PersonalProvider handles live policy.

    Only a supplied capability probe can provide account-specific evidence.
    """
    executable = shutil.which('agy')
    if executable is None:
        return ProviderStatus(PROVIDER, None, None, None, None, ('provider_unavailable',))
    if probe is None:
        return ProviderStatus(PROVIDER, None, None, None, None,
                              ('account_identity_unsupported', 'effective_credits_unsupported',
                               'model_unverified', 'version_unverified'))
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
    if not isinstance(status.reasons, tuple):
        return ('provider_not_ready',)
    if status.reasons:
        return status.reasons
    if status.personal is True:
        if (status.provider != PROVIDER or status.model not in (None, MODEL)
                or status.version not in (None, PERSONAL_VERSION)
                or (status.credits_protected is not None and status.credits_protected is not True)):
            return ('provider_not_ready',)
        return ()
    if (status.personal is not False or status.provider != PROVIDER
            or not isinstance(status.account_key, str) or not status.account_key.strip() or status.model != MODEL
            or status.credits_protected is not True or not status.version):
        return ('provider_not_ready',)
    return ()


def consent_destination(status: ProviderStatus) -> Destination:
    """Identify the grant for lookup even while runtime prerequisites are blocked."""
    if status.personal:
        return personal_destination()
    return Destination(PROVIDER, status.account_key or '', MODEL)


def require_ready(status: ProviderStatus) -> Destination:
    if reasons := blockers(status):
        raise ProviderNotReady(reasons)
    return consent_destination(status)


def readiness(reasons: tuple[str, ...], version_check: Json | None = None) -> Json:
    parts = []
    if not reasons:
        parts.append('Eligible for consent. A repository grant is required.')
    elif 'unsupported_version' not in reasons:
        parts.append('Consent blocked.')
    parts.extend(RUNTIME_GUIDANCE[r] for r in reasons if r in RUNTIME_GUIDANCE)
    parts.append({
        'verified': 'Doctor verified only the anonymous CLI version.',
        'failed': 'The optional CLI version check failed.',
        'unsupported': 'Doctor skipped the version check for an unsupported installation.',
        'unavailable': 'The optional version-check sandbox or CLI is unavailable.',
    }.get((version_check or {}).get('state'), 'The CLI version was not checked.'))
    if 'unsupported_version' not in reasons:
        parts.append(f'Each live session checks for agy {PERSONAL_VERSION} before prompting.')
    parts.append(PERSONAL_POLICY)
    return dict(state='blocked' if reasons else 'ready', summary=' '.join(parts))
