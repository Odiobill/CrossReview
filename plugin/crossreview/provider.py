"""Fail-closed prerequisites for the official Antigravity CLI."""

from collections.abc import Callable
from dataclasses import dataclass, field
import re
import shutil

from .contracts import Blocked, Json

PROVIDER = 'antigravity'
MODEL = 'gemini-4-neon-high'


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


def require_ready(status: ProviderStatus) -> Destination:
    if (status.reasons or status.provider != PROVIDER or not status.account_key
            or status.model != MODEL or status.credits_protected is not True or not status.version):
        raise Blocked('provider_not_ready')
    return Destination(status.provider, status.account_key, status.model)
