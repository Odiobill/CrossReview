"""One authorized writable turn, followed by local observation and reconciliation."""

from dataclasses import replace
from hashlib import sha256
import signal

from . import changes, screen
from .acp import InterruptedTurn
from .contracts import Blocked, Outcome
from .isolation import LaunchAuthorization
from .provider import ProviderNotReady, personal_destination, require_ready
from .repository import resolve
from .verdicts import implementation_report


def _refused(*reasons, **details):
    return Outcome('unavailable', 'none', None, (), reasons, None,
                   dict(summary='No implementation was launched.', **details),
                   metadata=dict(possibly_disclosed=False, possible_changes=False, prompt_sent=False))


def _duplicate(claim):
    if not claim.id:
        return _refused(claim.state)
    return Outcome('pending', 'none', None, (), ('duplicate', claim.state), claim.id,
                   dict(summary='Prior implementation receipt. Inspect the checkout before resuming.'),
                   metadata=dict(possible_changes=True))


def _frozen(host, before, package):
    try:
        return (resolve(host.primary, before.repo.worktree_id) == before.repo
                and changes.capture(before.repo, before.job) == before
                and screen.prepare_edit(before, before.job) == package)
    except Blocked:
        return False


def execute(service, host, job, ask, cancel, ask_permission) -> Outcome:
    if host.local_only or host.role not in (None, 'main'):
        return _refused('restricted_controller')
    ledger = service.ledger
    claim = result = None
    try:
        repo = resolve(host.primary, job.worktree_id)
        job = replace(job, worktree_id=repo.worktree_id)
        # Both lookups enforce vault exclusion. Another owner may have
        # completed and dirtied the checkout just before we took the lock.
        if prior := ledger.lookup_edit(repo, job):
            return _duplicate(prior)
        with ledger.writer(repo):
            if prior := ledger.lookup_edit(repo, job):
                return _duplicate(prior)
            if cancel.is_set():
                return _refused('cancelled')
            before = changes.capture(repo, job)
            package = screen.prepare_edit(before, job)
            dest = require_ready(service.inspect())
            if dest != personal_destination():
                return _refused('personal_destination_required')
            if job.plan is not None:
                grant = service.plans.edit_grant(repo, job.plan, dest)
            else:
                assignment = sha256(('implement:' + job.task_id).encode()).hexdigest()
                grant = service._authorize_edit(host, repo, dest, assignment, ask, cancel)
            if cancel.is_set():
                return _refused('cancelled')
            if grant.decision != 'enabled':
                return _refused(grant.decision)
            if not _frozen(host, before, package):
                return _refused('inputs_changed')
            if require_ready(service.inspect()) != dest or not service.store.current(grant) or cancel.is_set():
                return _refused('authorization_withdrawn')
            claim = ledger.claim_edit(grant, repo, job, package, before.fingerprint)
            if not claim.owner:
                return _duplicate(claim)
            try:
                result = _dispatch(service, host, before, package, grant, claim, cancel, ask_permission)
            finally:
                ledger.release(claim)
            return result
    except Exception as error:
        if result is not None:
            # Release or unlock failed after dispatch. Keep the evidence.
            return replace(result, state='incomplete', route='none', decision=None,
                           limitations=result.limitations + ('receipt_failed',))
        if claim and claim.owner:
            return Outcome('incomplete', 'none', None, (), ('service_failed',), claim.id,
                           dict(summary='Inspect the checkout for possible partial changes.'),
                           metadata=dict(possibly_disclosed=True, possible_changes=True))
        if isinstance(error, ProviderNotReady):
            return _refused(*error.reasons)
        if isinstance(error, Blocked):
            if error.paths:
                return _refused(error.code, overlap=list(error.paths))
            return _refused(error.code)
        return _refused('service_failed')


def _compare(report, observation):
    reasons = []
    if observation['unexpected_paths']:
        reasons.append('unexpected_changes')
    if set(report['changed_paths']) != set(observation['changed_paths']):
        reasons.append('path_mismatch')
    if report['status'] == 'partial':
        reasons.append('partial')
    elif (report['status'] == 'changed') != bool(report['changed_paths']):
        reasons.append('status_mismatch')
    if any(check['outcome'] == 'failed' for check in report['checks']):
        reasons.append('check_failed')
    return reasons


def _dispatch(service, host, before, package, grant, claim, cancel, ask_permission):
    metadata = dict(head=before.repo.head, worktree_id=before.repo.worktree_id,
                    provider=grant.dest.provider, model=grant.dest.model,
                    input_fingerprint=before.fingerprint, package_digest=package.digest,
                    digest_scope='selected prompt', possibly_disclosed=False,
                    possible_changes=False, prompt_sent=False)
    stage = 'reserved'
    reasons = []
    details = {}
    withdrawn = False

    def checkout_current(repo):
        # Also runs under the final receipt lock. Never open a nested transaction here.
        nonlocal withdrawn
        if changes.stable(before, resolved=repo):
            return True
        reasons.append('checkout_changed')
        withdrawn = True
        return False

    def check_authority(check_checkout):
        plan = before.job.plan
        repo = resolve(host.primary, before.repo.worktree_id) if plan is not None else None
        if repo is not None and repo != before.repo:
            raise Blocked('checkout_changed')
        if check_checkout and not checkout_current(repo):
            return
        if plan is None:
            active = service.store.current(grant)
        else:
            active = service.plans.edit_grant(repo, plan, grant.dest) == grant
        if not active:
            raise Blocked('authorization_withdrawn')

    def current(*, check_checkout=True):
        nonlocal withdrawn
        if withdrawn:
            return False
        try:
            if cancel.is_set():
                reasons.append('cancelled')
            elif require_ready(service.inspect()) != grant.dest:
                reasons.append('provider_changed')
            else:
                check_authority(check_checkout)
                if not cancel.is_set():
                    return not withdrawn
                reasons.append('cancelled')
        except ProviderNotReady as error:
            reasons.extend(error.reasons)
        except Blocked as error:
            reasons.append('revoked' if error.code in ('authorization_withdrawn', 'plan_inactive')
                           else error.code)
        except Exception:
            reasons.append('authorization_failed')
        withdrawn = True
        return False

    def authorized():
        nonlocal withdrawn
        if metadata['prompt_sent']:
            return current()
        # Before submission the full preimage comparison includes the checkout.
        if not current(check_checkout=False):
            return False
        if not _frozen(host, before, package):
            reasons.append('inputs_changed')
            withdrawn = True
            return False
        return current(check_checkout=False)

    def launched():
        metadata.update(possibly_disclosed=True, possible_changes=True)

    def submitted():
        nonlocal stage
        if not service.ledger.advance(claim, stage, 'submitted', cancelled=cancel.is_set):
            return False
        stage = 'submitted'
        return True

    def sent():
        metadata['prompt_sent'] = True

    process = None
    reply = None
    launch = LaunchAuthorization(authorized, current, launched)
    try:
        with service.launch(before.repo.root, grant.dest, launch) as process:
            try:
                with service._watch(process, current):
                    reply = service.turn(process, grant.dest, package, authorized, submitted,
                                         heartbeat=current, ask_permission=ask_permission, on_sent=sent)
                    if reply.permission_reasons:
                        metadata['permission_reasons'] = reply.permission_reasons
            except Blocked as error:
                reasons.append(error.code)
                if isinstance(error, InterruptedTurn):
                    metadata['permission_reasons'] = error.permission_reasons
                    reasons.extend(error.permission_reasons)
            except Exception:
                reasons.append('provider_failed')
        # The native guard exits with the child's status. During normal
        # cleanup a signal becomes a negative child code modulo 256.
        if getattr(process, 'exit_status', None) not in (0, 256 - signal.SIGTERM, 256 - signal.SIGKILL):
            reasons.append('shutdown_failed')
    except Exception as error:
        if process is not None:
            reasons.append('shutdown_failed')
        else:
            reasons.append(error.code if isinstance(error, Blocked) else 'provider_startup_failed')

    # The launch context owns shutdown. Even startup or shutdown failure
    # requires a bounded scan while we still hold the writer lock.
    def observe():
        try:
            observation = changes.observe(before)
        except Exception:
            observation = dict(complete=False, limitations=['observation_failed'])
        details['observation'] = observation
        if not observation['complete']:
            reasons.extend(observation['limitations'] or ['incomplete_observation'])
        return observation

    observation = observe()

    if stage == 'submitted' and not metadata['prompt_sent']:
        reasons.append('delivery_unconfirmed')
    if current() and reply is not None and metadata['prompt_sent']:
        try:
            if reply.model != grant.dest.model:
                raise Blocked('model_mismatch')
            report = implementation_report(reply)
            details['report'] = report
            if observation['complete']:
                reasons.extend(_compare(report, observation))
        except Blocked as error:
            reasons.append(error.code)
    elif not reasons:
        reasons.append('delivery_unconfirmed')

    try:
        if not reasons and authorized():
            metadata['report_digest'] = sha256(reply.text.encode()).hexdigest()
            result = Outcome('complete', 'external', 'reported', (), (), claim.id, details, metadata=metadata)
            if service.ledger.finish(claim, result, cancelled=cancel.is_set,
                                     checkout_current=checkout_current):
                return result
            # The checkout may have changed while waiting for the receipt lock.
            if current():
                reasons.append('receipt_failed')
            else:
                observe()
        if 'revoked' in reasons:
            # Recovery records revocation against the original generation.
            # Releasing an unrecovered reservation would mark it interrupted.
            prior = service.ledger.lookup_edit(before.repo, before.job)
            if not prior or prior.state != 'revoked':
                reasons.append('receipt_failed')
        else:
            target = 'uncertain' if stage == 'submitted' else 'interrupted'
            if not service.ledger.advance(claim, stage, target):
                reasons.append('receipt_failed')
    except Exception:
        reasons.append('receipt_failed')
    if withdrawn:
        details.pop('report', None)
        metadata.pop('report_digest', None)
    details['summary'] = ('Partial edits may remain. Inspect the checkout before resuming.'
                          if metadata['possible_changes'] else 'No implementation was launched.')
    return Outcome('incomplete', 'none', None, (), tuple(dict.fromkeys(reasons)), claim.id,
                   details, metadata=metadata)
