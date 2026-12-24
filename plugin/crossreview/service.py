"""One local controller call, from enrollment to receipt."""
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import re
import shutil
from threading import Event, Lock, Thread
from time import monotonic

from . import implementation
from .acp import AskPermission, InterruptedTurn, PersonalProvider, doctor_version
from .contracts import (Assignment, Blocked, Host, Json, Outcome, REVIEW_KINDS,
                        validate_implementation, validate_origin)
from .isolation import ConfinementCheck, LaunchAuthorization
from .plans import PlanTerms, target
from .provider import (MODEL, PERSONAL_VERSION, PROVIDER, RUNTIME_GUIDANCE,
                       ProviderNotReady, ProviderStatus, blockers,
                       consent_destination, personal_destination, readiness, require_ready)
from .quota import read_quota
from .receipts import Ledger
from .repository import registered, resolve
from .screen import prepare
from .snapshot import freeze
from .state import Challenge, Grant, Store
from .verdicts import assess

Ask = Callable[[Challenge], str]

# Action-specific required and optional fields, shared with MCP discovery.
PLAN_FIELDS = {
    'authorize_plan': (('name', 'scope', 'completion', 'request_id'), ('document', 'worktree_id')),
    'plan_status': ((), ('plan_id', 'cursor')),
    'complete_plan': (('plan_id',), ()),
    'revoke_plan': (('plan_id',), ()),
}
PLAN_PATTERNS = dict(worktree_id='^[0-9a-f]{64}$', plan_id='^pl_[0-9a-f]{32}$',
                     cursor='^(pl_)?[0-9a-f]{32}$')


def _result(state, reason: str | tuple[str, ...], receipt=None, metadata=None, *, unsent=False):
    limitations = (reason,) if isinstance(reason, str) else reason
    guidance = []
    if unsent:
        guidance.extend(RUNTIME_GUIDANCE[r] for r in limitations if r in RUNTIME_GUIDANCE)
        guidance.append('No request went to Antigravity for this attempt.')
    if state == 'fallback':
        guidance.append('The native route allows one independent local review of this scope. '
                        'This response contains no review.')
    elif unsent:
        guidance.append('No new review is authorized.' if state == 'pending' else
                        'This request has no local fallback.')
    details = dict(mode='personal', summary=' '.join(guidance)) if guidance else None
    return Outcome(state, 'native' if state == 'fallback' else 'none',
                   None, (), limitations, receipt, details=details, metadata=metadata)


def _native(job):
    return job.kind in REVIEW_KINDS and not job.external_only


@contextmanager
def _watch(process, current):
    done = Event()
    withdrawn = Event()

    def monitor():
        while not done.wait(0.05):
            try:
                if current():
                    continue
            except Exception:
                pass
            withdrawn.set()
            try:
                process.shutdown()
            except Exception:
                # The session also performs bounded cleanup on context exit.
                pass
            break

    thread = Thread(target=monitor)
    thread.start()
    try:
        yield
        if withdrawn.is_set():
            raise Blocked('authorization_withdrawn')
    finally:
        done.set()
        thread.join()


class Service:
    _watch = staticmethod(_watch)

    def __init__(self, store: Store, provider=None):
        self.store = store
        self.ledger = Ledger(store)
        self.plans = self.ledger.plans
        self.read_quota = read_quota
        self._quota_refresh_lock = Lock()
        self._quota_cache_lock = Lock()
        self._quota_cache = None
        self._production = provider is None
        if self._production:
            provider = PersonalProvider()
        self.inspect = provider.inspect_provider
        self.launch = provider.launch
        self.turn = provider.run_turn

    def _authorize(self, host, repo, dest, assignment, ask, cancel, manual=False, *, allow_upgrade=True):
        with self.store.transaction() as con:
            challenge = self.store.begin_in_transaction(con, repo.key, dest, assignment, manual,
                                                        allow_upgrade=allow_upgrade)
            if challenge is None:
                return self.store.effective_read_in_transaction(con, repo.key, dest)
        return self._enroll(host, repo, challenge, ask, cancel)

    def _authorize_edit(self, host, repo, dest, assignment, ask, cancel, manual=False) -> Grant:
        if host.local_only or host.role not in (None, 'main'):
            raise Blocked('restricted_controller')
        challenge = self.store.begin(repo.key, dest, assignment, manual, implementation=True)
        if isinstance(challenge, Grant):
            return challenge
        return self._enroll(host, repo, challenge, ask, cancel)

    def authorize_plan(self, host: Host, terms: PlanTerms, request_id: str, worktree_id: str | None,
                       ask: Ask, cancel: Event) -> dict:
        if host.local_only or host.role not in (None, 'main'):
            raise Blocked('restricted_controller')
        repo = resolve(host.primary, worktree_id)
        self._check_vault(repo)
        checkout = target(repo, terms)
        primary = resolve(host.primary, None)
        if primary.key != repo.key:
            raise Blocked('ambiguous_workspace')
        local_terms = replace(terms, document=None)
        workspace = target(primary, local_terms)
        dest = require_ready(self.inspect())
        challenge = self.plans.begin(repo, dest, terms, checkout, str(host.primary), request_id)
        if isinstance(challenge, dict):
            return challenge

        def verify():
            return (require_ready(self.inspect()) == dest
                    and resolve(host.primary, None) == primary and target(primary, local_terms) == workspace
                    and resolve(host.primary, worktree_id) == repo and target(repo, terms) == checkout)

        try:
            answer = 'cancel' if cancel.is_set() else ask(challenge)
            return self.plans.decide(challenge, answer, cancel, verify)
        except BaseException:
            self.plans.decide(challenge, 'cancel', cancel, verify)
            raise

    def _enroll(self, host, repo, challenge, ask, cancel):
        answer = 'cancel'
        try:
            choice = 'cancel' if cancel.is_set() else ask(
                replace(challenge, project=str(host.primary), target=str(repo.root)))
            if choice == 'decline' and 'implementation' not in challenge.scopes:
                answer = 'decline'
            elif (choice in ('accept', 'decline') and not cancel.is_set()
                  and resolve(host.primary, repo.worktree_id) == repo):
                destination = require_ready if choice == 'accept' else consent_destination
                if destination(self.inspect()) == challenge.dest:
                    answer = choice
        finally:
            grant = self.store.decide(challenge, answer, cancel)
        if choice == 'cancel':
            return replace(grant, decision='cancelled')
        if choice == 'form_unavailable' and grant.decision != 'stale':
            return replace(grant, decision='form_unavailable')
        return grant

    def _check_vault(self, repo):
        with self.store.transaction() as con:
            if self.store.vault_key(con) == repo.key:
                raise Blocked('vault_reserved')

    def _quota(self, host, repo, refresh, ask_quota, cancel):
        scope = (host.primary, repo.key, repo.worktree_id)
        local = dict(state='not_checked')
        unavailable = dict(state='unavailable', reason='quota_not_authorized')
        if host.local_only or host.role == 'child':
            return unavailable if refresh else local
        with self._quota_cache_lock:
            if self._quota_cache:
                workspace, expiry, observation = self._quota_cache
                if monotonic() >= expiry:
                    self._quota_cache = None
                elif not refresh and workspace == scope:
                    return dict(observation, cached=True)
        if not refresh:
            return local
        if not self._quota_refresh_lock.acquire(blocking=False):
            return dict(state='unavailable', reason='quota_busy')
        try:
            if cancel.is_set() or not ask_quota or ask_quota() != 'accept' or cancel.is_set():
                return unavailable
            with self._quota_cache_lock:
                self._quota_cache = None
            try:
                observation = self.read_quota(cancel)
            except Exception:
                return dict(state='unavailable', reason='quota_command_failed')
            if cancel.is_set():
                return dict(state='unavailable', reason='cancelled')
            if observation['state'] != 'available':
                return observation
            with self._quota_cache_lock:
                self._quota_cache = scope, monotonic() + 300, observation
            return dict(observation, cached=False)
        finally:
            self._quota_refresh_lock.release()

    def manage_plan(self, host: Host, action: str, fields: Json, ask: Ask, cancel: Event) -> Json:
        if host.role not in (None, 'main'):
            raise Blocked('restricted_controller')
        if not isinstance(action, str) or action not in PLAN_FIELDS or not isinstance(fields, dict):
            raise Blocked('invalid_arguments')
        required, optional = PLAN_FIELDS[action]
        if not set(required) <= fields.keys() <= set(required + optional):
            raise Blocked('invalid_arguments')
        for key, value in fields.items():
            if (not isinstance(value, str) or not value.strip()
                    or (key in PLAN_PATTERNS and not re.fullmatch(PLAN_PATTERNS[key], value))):
                raise Blocked('invalid_arguments')
        if action == 'authorize_plan':
            terms = PlanTerms(fields['name'], fields['scope'], fields['completion'], fields.get('document'))
            return self.authorize_plan(host, terms, fields['request_id'], fields.get('worktree_id'), ask, cancel)
        repo = resolve(host.primary, None, require_head=action not in ('plan_status', 'revoke_plan'))
        if action == 'plan_status':
            return self.ledger.plan_status(repo, fields.get('plan_id'), fields.get('cursor'))
        return self.ledger.close_plan(repo, fields['plan_id'], action, cancelled=cancel.is_set)

    def manage(self, host: Host, action: str, ask: Ask, *, refresh_quota: bool = False,
               ask_quota: Callable[[], str] | None = None, cancel: Event | None = None) -> Json:
        if type(refresh_quota) is not bool or (refresh_quota and action not in ('status', 'doctor')):
            raise Blocked('invalid_arguments')
        if action not in ('status', 'enable', 'disable', 'doctor', 'enable_implementation', 'disable_implementation'):
            raise Blocked('invalid_action')
        withdrawal = action in ('disable', 'disable_implementation')
        passive = action == 'status' and not refresh_quota
        repo = resolve(host.primary, None, require_head=not (withdrawal or passive))
        enabling = action in ('enable', 'enable_implementation')
        if enabling:
            self._check_vault(repo)
            if host.local_only or host.role not in (None, 'main'):
                raise Blocked('restricted_controller')
        if withdrawal:
            disable = self.store.disable if action == 'disable' else self.store.disable_implementation
            disable(repo.key)
            status = ProviderStatus(PROVIDER, None, None, None, None, ('offline_disable',),
                                    personal=action == 'disable_implementation')
        else:
            status = self.inspect()
        if enabling:
            authorize = self._authorize_edit if action == 'enable_implementation' else self._authorize
            authorize(host, repo, require_ready(status), 'manual', ask, cancel or Event(), True)
        dest = consent_destination(status) if status.personal or status.account_key else None
        with self.store.transaction() as con:
            if action in ('status', 'doctor') and self.store.vault_key(con) != repo.key:
                # Restore prerequisites from expired plan forms before reading either grant.
                self.plans.invalidate(con, repo.key)
            decision, edit = self.store.decisions_in_transaction(con, repo.key, dest)
            profile = self.store.profile_in_transaction(con, repo.key, dest or personal_destination())
        recent = self.ledger.recent(repo.key)
        result = dict(repository=str(repo.common), worktree=str(repo.root), worktree_id=repo.worktree_id,
                      registered={key: str(path) for key, path in registered(host.primary).items()},
                      account=None if status.personal else status.account_key,
                      destination=PROVIDER, model=MODEL, grant=decision, implementation_grant=edit,
                      reasons=blockers(status), recent=[], profile=profile)
        for index, receipt in enumerate(recent):
            if index >= 10 and receipt.route is not None:
                continue
            item = dict(id=receipt.id, state=receipt.state, route=receipt.route)
            if receipt.kind == 'implement':
                item.update(kind=receipt.kind, worktree_id=receipt.worktree_id,
                            possible_changes=receipt.possible_changes)
            result['recent'].append(item)
        if action == 'doctor':
            root = Path(__file__).resolve().parent.parent
            confinement = ConfinementCheck()
            result.update(git=shutil.which('git'), cli=shutil.which('agy'), version=status.version,
                          diagnostic_isolation=confinement.status, state='accessible',
                          credits_protected=status.credits_protected, module=str(Path(__file__)),
                          plugin_manifest=(root / '.codex-plugin/plugin.json').is_file(),
                          mcp_config=(root / '.mcp.json').is_file(), host_registration='unverified')
            if self._production:
                version, check = doctor_version(result['cli'], confinement)
                result.update(version=version, version_check=check)
                if version and version != PERSONAL_VERSION:
                    result['reasons'] += ('unsupported_version',)
            else:
                result['version_check'] = dict(state='verified' if status.version else 'unavailable')
        if action in ('status', 'doctor'):
            try:
                result.update(self.ledger.active_plans(repo))
            except Blocked as error:
                if error.code != 'vault_reserved':
                    raise
                # Vault reservation disables external access. Preserve local
                # diagnostics without exposing any historical plan metadata.
                result.update(active_plans=[], active_plans_truncated=False)
            result['disable_guidance'] = ('Use revoke_plan with a plan_id to stop one plan, '
                                          '$crossreview disable_implementation to end editing and all plans, '
                                          'or $crossreview disable to stop all external access.')
            result.update(mode='personal', session_model=None if status.personal else status.model,
                          readiness=readiness(result['reasons'], result.get('version_check')))
            result['quota'] = self._quota(host, repo, refresh_quota, ask_quota, cancel or Event())
        return result

    def execute(self, host: Host, job: Assignment, ask: Ask, cancel: Event, *,
                ask_permission: AskPermission | None = None) -> Outcome:
        try:
            validate_implementation(job)
            validate_origin(job, host)
        except Blocked as error:
            return _result('unavailable', error.code)
        if job.kind == 'implement':
            return implementation.execute(self, host, job, ask, cancel, ask_permission)
        if host.local_only or host.role == 'child':
            return _result('unavailable', 'restricted_controller')
        if cancel.is_set():
            return _result('pending', 'cancelled')
        try:
            repo = resolve(host.primary, job.worktree_id)
            self._check_vault(repo)
            job = replace(job, worktree_id=repo.worktree_id)
            snapshot = freeze(repo, job)
            if cancel.is_set():
                return _result('pending', 'cancelled')
            status = self.inspect()
            try:
                dest = require_ready(status)
            except ProviderNotReady as error:
                dest = consent_destination(status)
                grant = self.store.status(repo.key, dest)
                return self._unsent(host, snapshot, grant, cancel, error.reasons)
            if job.origin == 'controller':
                grant = self.store.status(repo.key, dest)
                profile = self.store.profile(repo.key, dest)
                if not profile['automatic_investigations']:
                    return self._unsent(host, snapshot, grant, cancel, profile['state'])
            else:
                key = ((job.run, job.gate, job.round) if job.origin == 'workflow'
                       else host.request_id or (job.kind, job.worktree_id, job.target_mode))
                assignment = sha256(repr(key).encode()).hexdigest()
                try:
                    grant = self._authorize(host, repo, dest, assignment, ask, cancel,
                                            allow_upgrade=job.origin == 'user')
                except ProviderNotReady as error:
                    return _result('incomplete', error.reasons, unsent=True)
            if cancel.is_set() or grant.decision in ('awaiting', 'stale', 'cancelled'):
                return _result('pending', 'consent_pending')
            if not self.store.current(grant):
                reason = 'authorization_withdrawn' if job.origin == 'controller' else grant.decision
                return self._unsent(host, snapshot, grant, cancel, reason)
            if resolve(host.primary, job.worktree_id) != repo or freeze(repo, job) != snapshot:
                return _result('pending', 'inputs_changed')
            try:
                package = prepare(snapshot, job)
            except Blocked as error:
                return self._unsent(host, snapshot, grant, cancel, error.code)
            claim = self.ledger.claim(grant, host, job, package, fingerprint=snapshot.fingerprint)
            if not claim.owner:
                if _native(job):
                    return self._take_native(claim, cancel, claim.state)
                return _result('pending', claim.state, claim.id)
            try:
                return self._dispatch(host, snapshot, package, grant, claim, cancel, ask_permission)
            finally:
                self.ledger.release(claim)
        except Blocked as error:
            return _result('incomplete', error.code)
        except Exception:
            return _result('incomplete', 'service_failed')

    def _unsent(self, host, snapshot, grant, cancel, reason):
        job = snapshot.job
        if resolve(host.primary, job.worktree_id) != snapshot.repo or freeze(snapshot.repo, job) != snapshot:
            return _result('pending', 'inputs_changed')
        if cancel.is_set():
            return _result('pending', 'cancelled')
        if not _native(job):
            return _result('unavailable', reason, unsent=True)
        claim = self.ledger.claim(grant, host, job, None, fingerprint=snapshot.fingerprint,
                                  cancelled=cancel.is_set)
        return self._take_native(claim, cancel, reason, unsent=True)

    def _take_native(self, claim, cancel, reason, *, unsent=False):
        if claim.owner or (not cancel.is_set() and self.ledger.take_native(claim, cancelled=cancel.is_set)):
            return _result('fallback', reason, claim.id, unsent=unsent)
        if cancel.is_set():
            return _result('pending', 'cancelled', claim.id or None)
        return _result('pending', reason, claim.id, unsent=unsent)

    def _dispatch(self, host, snapshot, package, grant, claim, cancel, ask_permission):
        job = snapshot.job
        stage = 'reserved'
        metadata = dict(base=snapshot.base, head=snapshot.head, provider=grant.dest.provider,
                        input_fingerprint=snapshot.fingerprint,
                        model=grant.dest.model, worktree_id=job.worktree_id,
                        package_digest=package.digest, digest_scope='selected prompt',
                        possibly_disclosed=False)

        # The monitor can detect lost readiness first and shut down the provider.
        # Keep its reasons even if the turn then reports only a transport failure.
        readiness_reasons = ()

        def current():
            nonlocal readiness_reasons
            try:
                return (not cancel.is_set() and require_ready(self.inspect()) == grant.dest
                        and self.store.current(grant) and not cancel.is_set())
            except ProviderNotReady as error:
                readiness_reasons = error.reasons
                raise

        def matches():
            return (resolve(host.primary, job.worktree_id) == snapshot.repo
                    and freeze(snapshot.repo, job) == snapshot
                    and prepare(snapshot, job) == package)

        def authorized():
            return current() and matches() and current()

        def record_launch():
            metadata['possibly_disclosed'] = True

        def submitted():
            nonlocal stage
            if not self.ledger.advance(claim, stage, 'submitted'):
                return False
            stage = 'submitted'
            return True

        try:
            if not authorized():
                raise Blocked('authorization_withdrawn')
            launch = LaunchAuthorization(authorized, current, record_launch)
            with self.launch(snapshot.repo.root, grant.dest, launch) as process, _watch(process, current):
                reply = self.turn(process, grant.dest, package, authorized, submitted, heartbeat=current,
                                  ask_permission=ask_permission)
            if reply.permission_reasons:
                metadata['permission_reasons'] = reply.permission_reasons
            if reply.model != grant.dest.model:
                raise Blocked('model_mismatch')
            references = snapshot.tracked | package.files.keys() | snapshot.before.keys()
            result = assess(job, reply, references - snapshot.binary_paths)
            if result.state != 'complete':
                reason = ('invalid_response', *result.limitations)
            else:
                accepted = dict(metadata, report_digest=sha256(reply.text.encode()).hexdigest())
                if package.binary_changes:
                    accepted['binary_changes'] = package.binary_changes
                    result = replace(result,
                                     decision='verify_binaries' if result.decision == 'approve' else 'open',
                                     limitations=(*result.limitations, 'binary_verification_required'))
                result = replace(result, receipt_id=claim.id, metadata=accepted)
                if authorized() and self.ledger.finish(claim, result, cancelled=cancel.is_set):
                    return result
                reason = 'authorization_withdrawn'
        except Blocked as error:
            if isinstance(error, ProviderNotReady):
                readiness_reasons = error.reasons
            reason = error.code
            if isinstance(error, InterruptedTurn):
                metadata['permission_reasons'] = error.permission_reasons
                reason = (error.code, *error.permission_reasons)
        except Exception:
            reason = 'provider_failed'

        try:
            same = matches()
        except Exception:
            same = False
        if cancel.is_set() or not same:
            self.ledger.advance(claim, stage, 'interrupted')
            return _result('pending', 'cancelled' if cancel.is_set() else 'inputs_changed', claim.id, metadata)
        unsent = bool(readiness_reasons) and not metadata['possibly_disclosed']
        reason = readiness_reasons or reason
        if _native(job):
            won = self.ledger.advance(claim, stage, 'native', cancelled=cancel.is_set)
            if not won and cancel.is_set():
                self.ledger.advance(claim, stage, 'interrupted')
                return _result('pending', 'cancelled', claim.id, metadata)
            return _result('fallback' if won else 'pending', reason, claim.id, metadata, unsent=unsent)
        self.ledger.advance(claim, stage, 'uncertain' if stage == 'submitted' else 'interrupted')
        return _result('unavailable', reason, claim.id, metadata, unsent=unsent)
