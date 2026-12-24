"""One authorized writable turn, followed by local observation and reconciliation."""

from dataclasses import replace
from hashlib import sha256
import signal

from . import changes, screen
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

    def active_grant():
        if before.job.plan is None:
            return service.store.current(grant)
        repo = resolve(host.primary, before.repo.worktree_id)
        if repo != before.repo:
            raise Blocked('checkout_changed')
        return service.plans.edit_grant(repo, before.job.plan, grant.dest) == grant

    def current():
        nonlocal withdrawn
        if withdrawn:
            return False
        try:
            if cancel.is_set():
                reasons.append('cancelled')
            elif require_ready(service.inspect()) != grant.dest:
                reasons.append('provider_changed')
            elif not active_grant():
                reasons.append('revoked')
            elif cancel.is_set():
                reasons.append('cancelled')
            else:
                return not withdrawn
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
        if not current():
            return False
        if metadata['prompt_sent']:
            matches = changes.stable(before)
        else:
            matches = _frozen(host, before, package)
        if not matches:
            reasons.append('checkout_changed' if metadata['prompt_sent'] else 'inputs_changed')
            withdrawn = True
            return False
        return current()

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
            except Blocked as error:
                reasons.append(error.code)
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
    try:
        observation = changes.observe(before)
    except Exception:
        observation = dict(complete=False, limitations=['observation_failed'])
    details['observation'] = observation
    if not observation['complete']:
        reasons.extend(observation['limitations'] or ['incomplete_observation'])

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
            if service.ledger.finish(claim, result, cancelled=cancel.is_set):
                return result
            # Cancellation or revocation can reject the final transition.
            if current():
                reasons.append('receipt_failed')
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
