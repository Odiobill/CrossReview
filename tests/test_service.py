from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from crossreview import isolation
from crossreview.contracts import Host
from crossreview.provider import require_ready
from crossreview.repository import resolve
from crossreview.screen import materialize
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = make_repo(Path(temp.name) / 'a')
        self.repo = resolve(root, None)
        self.host = Host(root, 'one', 'main', False)
        (root / 'file.txt').write_text('updated')
        self.job = replace(case('ordinary'), base=self.repo.head, head=None,
                           target_mode='working', context_paths=())
        self.provider = Provider()
        self.store = Store(root.parent / 'private/state')
        self.service = Service(self.store, self.provider)
        self.other = Service(Store(self.store.path), self.provider)
        self.ask = Decisions('accept', 'accept')
        self.cancel = Event()

    def execute(self, service=None):
        return (service or self.service).execute(self.host, self.job, self.ask, self.cancel)

    def disable(self):
        self.other.manage(self.host, 'disable', self.ask)

    def test_reserved_review(self):
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        self.assertIn("vault_reserved", self.execute().limitations)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_reserved_linked_checkout_and_unrelated_source(self):
        linked = link(self.host.primary, self.host.primary.parent / 'linked')
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        result = self.service.execute(replace(self.host, primary=linked), self.job, self.ask, self.cancel)
        self.assertIn('vault_reserved', result.limitations)
        self.assertEqual(self.provider.prompt_count, 0)
        unrelated = make_repo(self.host.primary.parent / 'unrelated')
        (unrelated / 'file.txt').write_text('updated')
        result = self.service.execute(replace(self.host, primary=unrelated),
                                      replace(self.job, base=resolve(unrelated, None).head), self.ask, self.cancel)
        self.assertEqual(result.state, 'complete')
        self.assertEqual(self.provider.prompt_count, 1)

    def lose_readiness(self):
        self.provider.status = replace(self.provider.status, model=None, credits_protected=None,
                                       reasons=('model_unverified', 'effective_credits_unverified'))

    def test_readiness_lost_during_consent(self):
        def accept(challenge):
            self.lose_readiness()
            return 'accept'

        self.ask = accept
        result = self.execute()
        self.assertEqual((result.state, result.route, result.receipt_id), ('incomplete', 'none', None))
        self.assertEqual(result.limitations, ('model_unverified', 'effective_credits_unverified'))
        self.assertIn('No request', result.details['summary'])
        self.assertEqual(self.provider.prompt_count, 0)
        self.assertEqual(self.service.ledger.recent(self.repo.key), [])
        self.assertNotEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'enabled')

    def test_readiness_lost_before_sandbox_launch(self):
        def staging(package, destination, authorized):
            self.lose_readiness()
            return self.provider.sandbox(package, destination, authorized)

        self.service.sandbox = staging
        result = self.execute()
        self.assertEqual((result.state, result.route), ('fallback', 'native'))
        self.assertFalse(result.metadata['possibly_disclosed'])
        self.assertEqual(result.limitations, ('model_unverified', 'effective_credits_unverified'))
        self.assertIn('No request', result.details['summary'])
        self.assertEqual(self.provider.prompt_count, 0)

    def test_readiness_lost_after_submission(self):
        self.provider.before_return = self.lose_readiness
        result = self.execute()
        self.assertEqual((result.state, result.route), ('fallback', 'native'))
        self.assertTrue(result.metadata['possibly_disclosed'])
        self.assertEqual(result.limitations, ('model_unverified', 'effective_credits_unverified'))
        self.assertNotIn('no request', result.details['summary'].lower())
        self.assertTrue(result.receipt_id)
        repeat = self.execute()
        self.assertEqual((repeat.state, repeat.route, repeat.receipt_id), ('pending', 'none', result.receipt_id))
        self.assertEqual(self.provider.prompt_count, 1)

    def test_monitor_detects_readiness_loss_after_launch(self):
        self.job = replace(self.job, external_only=True)
        self.provider.silent = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.execute)
            self.assertTrue(self.provider.started.wait(4))
            self.lose_readiness()
            result = future.result(4)
        self.assertTrue(self.provider.terminated)
        self.assertEqual((result.state, result.route), ('unavailable', 'none'))
        self.assertTrue(result.metadata['possibly_disclosed'])
        self.assertEqual(result.limitations, ('model_unverified', 'effective_credits_unverified'))
        self.assertIsNone(result.details)
        self.assertEqual(self.service.ledger.recent(self.repo.key)[0].state, 'uncertain')

    def test_disable_while_waiting(self):
        provider, store = self.provider, self.store
        provider.silent = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.execute)
            self.assertTrue(provider.started.wait(4))
            old_grant = store.status(self.repo.key, require_ready(provider.status))
            self.assertEqual(self.execute(self.other).state, 'pending')
            self.disable()
            self.other.manage(self.host, 'enable', self.ask)
            result = future.result(4)
        self.assertEqual(provider.prompt_count, 1)
        self.assertTrue(provider.terminated)
        self.assertFalse(store.current(old_grant))
        self.assertNotEqual(result.state, 'complete')
        self.execute()
        self.assertEqual(provider.prompt_count, 1)

    def test_revoked_external_only_dispatch_releases_owner_after_shutdown(self):
        self.job = replace(self.job, external_only=True)
        self.provider.silent = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.execute)
            self.assertTrue(self.provider.started.wait(4))
            self.disable()
            result = future.result(4)
        self.assertTrue(self.provider.terminated)
        self.assertEqual(self.provider.prompt_count, 1)
        self.assertEqual(result.state, 'unavailable')
        with self.store.transaction() as con:
            self.assertFalse(self.service.ledger.external_active(con, self.repo.key))
            state, token = con.execute('SELECT state, token FROM receipts WHERE id=?', (result.receipt_id,)).fetchone()
            self.assertEqual((state, token), ('revoked', None))
            self.store.reserve_vault(con, self.repo.key)

    def test_disable_during_staging_prevents_launch(self):
        def stage(package, path):
            materialize(package, path)
            self.disable()

        self.service.sandbox = isolation.sandbox
        with patch.object(isolation, 'inspect_provider', self.provider.inspect_provider), \
             patch.object(isolation, '_verified_runtime', return_value=Path('/synthetic')), \
             patch.object(isolation, 'confinement_status', return_value='ready'), \
             patch.object(isolation, 'materialize', stage), \
             patch.object(isolation, '_start') as start:
            result = self.execute()
        start.assert_not_called()
        self.assertFalse(result.metadata['possibly_disclosed'])
        self.assertEqual(result.route, 'native')
        self.assertIn('authorization_withdrawn', result.limitations)

    def test_disable_before_prompt(self):
        self.provider.before_prompt = self.disable
        self.assertNotEqual(self.execute().state, 'complete')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_disable_before_commit(self):
        self.provider.before_return = self.disable
        self.assertNotEqual(self.execute().state, 'complete')

    def test_changed_report(self):
        report = self.host.primary / 'report.md'
        report.write_text('report')
        self.job = replace(self.job, artifact_paths=('report.md',))
        self.provider.before_return = lambda: report.write_text('edited')
        self.assertEqual(self.execute().state, 'pending')
        self.assertNotEqual(self.execute().state, 'complete')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_cancel_and_continue(self):
        self.provider.before_return = self.cancel.set
        self.assertEqual(self.execute().state, 'pending')
        self.cancel.clear()
        self.assertEqual(self.execute(self.other).state, 'fallback')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_negative(self):
        result = self.execute()
        self.assertEqual((result.state, result.decision), ('complete', 'open'))
        receipt = self.other.ledger.recent(self.repo.key)[0]
        self.assertEqual(receipt.report_digest, result.metadata['report_digest'])
        self.assertTrue(receipt.report_digest)
        self.assertNotIn(b'Checked behavior', self.store.path.read_bytes())
        self.assertEqual(self.execute(self.other).state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_decline_enable_status(self):
        self.ask = Decisions('decline', 'accept')
        self.assertEqual(self.execute().state, 'fallback')
        self.assertEqual(self.other.manage(self.host, 'enable', self.ask)['grant'], 'enabled')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(len(self.ask.forms), 2)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_decline_survives_head_change(self):
        def decline(challenge):
            run(self.repo.root, 'commit', '--allow-empty', '-qm', 'advance HEAD')
            return 'decline'

        self.ask = decline
        self.execute()
        self.assertEqual(self.other.manage(self.host, 'status', self.ask)['grant'], 'declined')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_decline_survives_lost_readiness(self):
        initial = self.provider.status

        def decline(challenge):
            self.provider.status = replace(initial, account_key=None)
            return 'decline'

        self.ask = decline
        self.execute()
        self.provider.status = initial
        self.host = replace(self.host, request_id='other')
        self.ask = Decisions('accept')
        self.assertEqual(self.execute(self.other).route, 'native')
        self.assertFalse(self.ask.forms)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_status_includes_older_unresolved_receipt(self):
        self.provider.before_return = self.cancel.set
        interrupted = self.execute()
        self.cancel.clear()
        self.disable()
        for i in range(11):
            self.host = replace(self.host, request_id=str(i))
            self.assertEqual(self.execute().route, 'native')
        recent = self.other.manage(self.host, 'status', self.ask)['recent']
        self.assertIn(dict(id=interrupted.receipt_id, state='interrupted', route=None), recent)
        self.assertEqual(len(recent), 11)

    def test_unsupported(self):
        self.provider.status = replace(self.provider.status, account_key=None)
        self.job = replace(self.job, external_only=True)
        self.assertEqual(self.execute().state, 'unavailable')
        status = self.service.manage(self.host, 'status', self.ask)
        self.assertEqual(status['readiness']['state'], 'blocked')
        self.assertEqual(status['reasons'], ('provider_not_ready',))
        self.disable()
        self.assertEqual(self.service.manage(self.host, 'status', self.ask)['grant'], 'disabled')
        self.assertFalse(self.ask.forms)

    def test_unreadable_state(self):
        self.store.path.chmod(0o644)
        self.assertIn('state_unreadable', self.execute().limitations)
        self.assertFalse(self.ask.forms)

    def test_scope_before_form(self):
        for job in (replace(self.job, base=None), replace(self.job, head='missing'),
                    replace(self.job, artifact_paths=('absent.md',))):
            self.job = job
            self.assertEqual(self.execute().state, 'incomplete')
            self.assertFalse(self.ask.forms)

    def test_edit_during_form(self):
        def edit(challenge):
            (self.repo.root / 'file.txt').write_text('different')
            return 'accept'

        self.ask = edit
        self.assertNotEqual(self.execute().state, 'complete')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_cancel_during_manual_enable(self):
        def accept(challenge):
            self.cancel.set()
            return 'accept'

        self.service.manage(self.host, 'enable', accept, cancel=self.cancel)
        self.assertEqual(self.other.manage(self.host, 'status', self.fail)['grant'], 'missing')

    def test_cancel_form(self):
        self.ask = Decisions('cancel')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.execute().state, 'fallback')
        self.assertEqual(len(self.ask.forms), 1)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_disable_during_permission(self):
        self.provider.read = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.execute)
            self.assertTrue(self.provider.read_started.wait(4))
            self.disable()
            self.assertEqual(future.result(4).state, 'fallback')
        self.assertFalse(self.provider.allowed)
        self.assertTrue(self.provider.terminated)

    def test_doctor(self):
        result = self.service.manage(self.host, 'doctor', self.ask)
        self.assertIn(self.repo.worktree_id, result['registered'])
        self.assertIn('isolation', result)
        self.assertFalse(self.ask.forms)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_provider_failure(self):
        def fail():
            raise TimeoutError('secret stderr')

        self.provider.before_return = fail
        self.job = replace(self.job, kind='delegate')
        result = self.execute()
        self.assertEqual(result.state, 'unavailable')
        self.assertNotIn('secret', repr(result))
        self.assertTrue(result.metadata['possibly_disclosed'])
        self.assertIsNone(result.details)
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_post_launch_fallback_never_claims_unsent(self):
        self.provider.text = 'invalid'
        result = self.execute()
        self.assertEqual(result.route, 'native')
        self.assertTrue(result.metadata['possibly_disclosed'])
        summary = (result.details or {}).get('summary', '').lower()
        self.assertIn('one independent local review', summary)
        self.assertNotIn('no request', summary)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_disclosure_blocked_falls_back_once(self):
        (self.host.primary / 'file.txt').write_text('password=synthetic-secret')
        result = self.execute()
        self.assertEqual((result.state, result.route), ('fallback', 'native'))
        self.assertIn('suspected_secret', result.limitations)
        self.assertEqual(self.execute(self.other).state, 'pending')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_continue_after_sign_out(self):
        self.provider.before_return = self.cancel.set
        first = self.execute()
        self.assertEqual(first.state, 'pending')
        self.cancel.clear()
        self.provider.status = replace(self.provider.status, account_key=None)
        result = self.execute(self.other)
        self.assertEqual((result.state, result.receipt_id), ('fallback', first.receipt_id))
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_continue_after_disable_checks_inputs(self):
        self.provider.before_return = self.cancel.set
        first = self.execute()
        self.assertEqual(first.state, 'pending')
        self.cancel.clear()
        self.disable()
        path = self.repo.root / 'file.txt'
        path.write_text('different')
        self.assertEqual(self.execute().state, 'pending')
        path.write_text('updated')
        result = self.execute(self.other)
        self.assertEqual((result.state, result.receipt_id), ('fallback', first.receipt_id))
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)
