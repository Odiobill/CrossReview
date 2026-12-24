from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import hashlib
import json
import unittest
from unittest.mock import patch

from crossreview.contracts import Host
from crossreview.provider import personal_status, require_ready
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case, implementation
from tests.fakes import Decisions, Provider, cancel_while_reader_blocks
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

    def add_capture(self):
        capture = self.repo.root / 'capture.webp'
        capture.write_bytes(b'RIFF\x00image')
        run(self.repo.root, 'add', 'capture.webp')
        return capture

    def investigation(self):
        self.provider.status = personal_status()
        self.provider.text = json.dumps(dict(kind='delegate', text='Updated file',
                                             sources=['file.txt'], limitations=[]))
        self.service.manage(self.host, 'enable', Decisions('accept'))
        self.ask = self.fail
        self.job = replace(self.job, kind='delegate', origin='controller')

    def test_controller_investigation_only(self):
        self.investigation()
        for host in (replace(self.host, role='child'), replace(self.host, role='other'),
                     replace(self.host, local_only=True)):
            out = self.service.execute(host, self.job, self.fail, Event())
            self.assertEqual(out.state, 'unavailable')
        for job in (implementation(origin='controller'), replace(self.job, kind='ordinary'),
                    replace(self.job, target_mode='draft'), replace(self.job, run='r'),
                    replace(self.job, gate='g'), replace(self.job, round=0),
                    replace(self.job, task_id='t'), replace(self.job, plan='p'),
                    replace(self.job, write_paths=('file.txt',)), replace(self.job, include_existing=('file.txt',)),
                    replace(self.job, origin='workflow', run='r', gate='g', round=0)):
            with self.subTest(job=job):
                out = self.service.execute(self.host, job, self.fail, Event())
                self.assertEqual((out.state, out.route), ('unavailable', 'none'))
        self.assertEqual(self.provider.prompt_count, 0)

    def test_investigation_reuses_consent(self):
        self.investigation()
        provider = self.provider
        restarted = Service(Store(self.store.path), provider)
        with patch.object(restarted, 'turn', wraps=provider.run_turn) as turn:
            out = self.execute(restarted)
            self.assertEqual(out.decision, 'delivered')
            package = turn.call_args.args[2]
            self.assertNotIn(b'"origin"', package.prompt)
        duplicate = self.execute()
        self.assertEqual((duplicate.state, duplicate.receipt_id), ('pending', out.receipt_id))
        self.assertEqual(provider.prompt_count, 1)

    def test_investigation_and_review_share_a_host_request(self):
        review = (self.job, self.provider.text, 'open')
        self.investigation()
        investigation = (self.job, self.provider.text, 'delivered')
        for first, second in ((investigation, review), (review, investigation)):
            with self.subTest(first=first[0].kind):
                self.host = replace(self.host, request_id=first[0].kind)
                receipts = {}
                for self.job, self.provider.text, decision in (first, second):
                    out = self.execute()
                    self.assertEqual(out.decision, decision)
                    receipts[self.job.kind] = out.receipt_id
                self.assertNotEqual(receipts['ordinary'], receipts['delegate'])
                for job in (review[0], investigation[0], replace(investigation[0], origin='user')):
                    repeat = self.other.execute(self.host, job, self.fail, Event())
                    self.assertEqual((repeat.state, repeat.route, repeat.receipt_id),
                                     ('pending', 'none', receipts[job.kind]))
        self.assertEqual(self.provider.prompt_count, 4)

    def test_investigation_loses_consent_before_prompt(self):
        self.investigation()
        self.provider.before_prompt = self.disable
        out = self.execute()
        self.assertIn('authorization_withdrawn', out.limitations)
        self.assertEqual((out.route, self.provider.prompt_count), ('none', 0))

    def test_investigation_unready_or_malformed_never_falls_back(self):
        self.investigation()
        self.provider.status = personal_status(('missing_runtime',))
        out = self.execute()
        self.assertEqual((out.route, self.provider.prompt_count), ('none', 0))
        self.assertIn('missing_runtime', out.limitations)
        self.provider.status = personal_status()
        self.provider.text = 'not JSON'
        out = self.execute()
        self.assertEqual((out.route, self.provider.prompt_count), ('none', 1))
        self.assertIn('invalid_response', out.limitations)
        self.assertEqual(self.execute(self.other).route, 'none')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_mixed_approval_requires_local_verification(self):
        capture = self.add_capture()
        body = json.loads(self.provider.text)
        body.update(decision='approve', findings=[])
        body['dimensions']['conclusion']['decision'] = 'approve'
        self.provider.text = json.dumps(body)
        result = self.execute()
        self.assertEqual((result.state, result.decision), ('complete', 'verify_binaries'))
        self.assertIn('binary_verification_required', result.limitations)
        self.assertEqual(result.metadata['binary_changes'][capture.name]['after']['sha256'],
                         hashlib.sha256(capture.read_bytes()).hexdigest())
        self.assertEqual(result.details['decision'], 'approve')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_mixed_open_stays_open(self):
        self.add_capture()
        result = self.execute()
        self.assertEqual((result.state, result.decision), ('complete', 'open'))
        self.assertIn('binary_verification_required', result.limitations)
        self.assertTrue(result.evidence)

    def test_binary_drift_invalidates_text_review(self):
        capture = self.add_capture()
        self.provider.before_return = lambda: capture.write_bytes(b'RIFF\x00different')
        result = self.execute()
        self.assertEqual(result.state, 'pending')
        self.assertIn('inputs_changed', result.limitations)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_omitted_binary_is_not_text_review_evidence(self):
        capture = self.add_capture()
        body = json.loads(self.provider.text)
        body.update(decision='approve', findings=[])
        body['dimensions']['conclusion'].update(decision='approve', reference=capture.name)
        self.provider.text = json.dumps(body)
        result = self.execute()
        self.assertEqual(result.state, 'fallback')
        self.assertIn('contract_mismatch', result.limitations)
        self.assertEqual(self.provider.prompt_count, 1)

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

    def test_readiness_lost_before_launch(self):
        def interrupt(root, destination, authorized):
            self.lose_readiness()
            return self.provider.launch(root, destination, authorized)

        self.service.launch = interrupt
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

    def cancel_in_receipt_transaction(self, operation):
        ledger = self.service.ledger
        write = getattr(ledger, operation)

        def wrapped(*args, **kwargs):
            if operation == 'advance' and args[2] != 'native':
                return write(*args, **kwargs)
            return cancel_while_reader_blocks(self.store.path, self.cancel, write, *args, **kwargs)

        with patch.object(ledger, operation, wrapped):
            result = self.execute()
        self.assertTrue(self.cancel.is_set())
        self.cancel.clear()
        self.assertEqual((result.state, result.route, result.limitations), ('pending', 'none', ('cancelled',)))
        self.assertIsNone(result.decision)
        return result

    def assert_interrupted(self, result):
        receipt, = self.other.ledger.recent(self.repo.key)
        self.assertEqual(receipt.id, result.receipt_id)
        self.assertEqual((receipt.state, receipt.route, receipt.report_digest), ('interrupted', None, None))

    def assert_one_recovery(self, result, prompts=1):
        continued = self.execute(self.other)
        self.assertEqual((continued.state, continued.receipt_id), ('fallback', result.receipt_id))
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, prompts)

    def test_cancel_inside_review_finish(self):
        result = self.cancel_in_receipt_transaction('finish')
        self.assert_interrupted(result)
        self.assert_one_recovery(result)

    def test_cancel_inside_delegate_finish(self):
        self.job = replace(self.job, kind='delegate')
        self.provider.text = json.dumps(dict(kind='delegate', text='Draft', sources=['file.txt'], limitations=[]))
        result = self.cancel_in_receipt_transaction('finish')
        self.assertIsNone(result.text)
        self.assert_interrupted(result)
        self.assertEqual(self.execute(self.other).state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_cancel_inside_initial_native_claim(self):
        self.lose_readiness()
        result = self.cancel_in_receipt_transaction('claim')
        self.assertIsNone(result.receipt_id)
        self.assertEqual(self.other.ledger.recent(self.repo.key), [])
        self.assertEqual(self.execute(self.other).state, 'fallback')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_cancel_inside_native_transition(self):
        self.provider.text = 'invalid'
        result = self.cancel_in_receipt_transaction('advance')
        self.assert_interrupted(result)
        self.assert_one_recovery(result)

    def test_cancel_inside_native_transition_before_submission(self):
        def fail():
            raise TimeoutError()

        self.provider.before_prompt = fail
        result = self.cancel_in_receipt_transaction('advance')
        self.assert_interrupted(result)
        self.assert_one_recovery(result, prompts=0)

    def check_cancelled_takeover(self, ready):
        self.provider.before_return = self.cancel.set
        first = self.execute()
        self.cancel.clear()
        if not ready:
            self.lose_readiness()
        result = self.cancel_in_receipt_transaction('take_native')
        self.assertEqual(result.receipt_id, first.receipt_id)
        self.assert_interrupted(result)
        self.assert_one_recovery(first)

    def test_cancel_inside_native_takeover(self):
        self.check_cancelled_takeover(ready=True)

    def test_cancel_inside_native_takeover_after_readiness_loss(self):
        self.check_cancelled_takeover(ready=False)

    def test_cancel_and_continue(self):
        self.provider.before_return = self.cancel.set
        self.assertEqual(self.execute().state, 'pending')
        self.cancel.clear()
        self.assertEqual(self.execute(self.other).state, 'fallback')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_linked_working_change_after_prompt_invalidates_result(self):
        linked = link(self.host.primary, self.host.primary.parent / 'linked')
        (linked / 'file.txt').write_text('submitted')
        self.job = replace(self.job, worktree_id=resolve(linked, None).worktree_id)
        self.provider.before_return = lambda: (linked / 'file.txt').write_text('superseded')
        result = self.execute()
        self.assertEqual((result.state, result.limitations), ('pending', ('inputs_changed',)))

    def test_unchanged_tracked_evidence_without_supplying_its_content(self):
        (self.repo.root / 'context.py').write_text('unchanged context')
        run(self.repo.root, 'add', 'context.py')
        run(self.repo.root, 'commit', '-qm', 'context')
        self.job = replace(self.job, base='HEAD')
        self.provider.text = self.provider.text.replace('file.txt', 'context.py')
        self.assertEqual(self.execute().state, 'complete')
        self.host = replace(self.host, request_id='unknown')
        self.provider.text = self.provider.text.replace('context.py', 'invented.py')
        self.assertIn('invalid_response', self.execute().limitations)

    def test_singleton_evidence_preserves_wire_digest(self):
        body = json.loads(self.provider.text)
        body['findings'][0]['evidence'] = ['file.txt']
        self.provider.text = json.dumps(body, indent=2)
        expected_digest = hashlib.sha256(self.provider.text.encode('utf-8')).hexdigest()

        result = self.execute()
        self.assertEqual((result.state, result.decision), ('complete', 'open'))
        self.assertEqual(result.evidence[0].evidence, 'file.txt')
        receipt = self.other.ledger.recent(self.repo.key)[0]
        self.assertEqual(receipt.report_digest, expected_digest)
        self.assertEqual(result.metadata['report_digest'], expected_digest)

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
        self.assertIn('diagnostic_isolation', result)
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

    def test_markdown_recheck_has_safe_diagnostic_and_one_fallback(self):
        run(self.repo.root, 'commit', '-qam', 'correction')
        (self.repo.root / 'fix.md').write_text('Return a table of updated findings.')
        self.job = replace(case('fix'), base=self.repo.head, head='HEAD', context_paths=(),
                           artifacts=(('fix_report', 'fix.md'),), round=1)
        self.provider.text = '### Verdict\n| ID | Result |\n| F1 | private-marker |'
        result = self.execute()
        self.assertEqual((result.state, result.route, result.decision), ('fallback', 'native', None))
        self.assertIn('invalid_response', result.limitations)
        self.assertIn('invalid_json', result.limitations)
        self.assertNotIn('private-marker', repr(result))
        self.assertEqual(self.execute(self.other).state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_invalid_contract_is_distinct_from_non_json(self):
        self.provider.text = '{"kind":"ordinary","decision":"approve"}'
        result = self.execute()
        self.assertIn('contract_mismatch', result.limitations)
        self.assertIsNone(result.decision)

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
