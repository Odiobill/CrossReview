from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

from crossreview import changes, verdicts
from crossreview.acp import Reply
from crossreview.contracts import Blocked, Host
from crossreview.plans import PlanTerms
from crossreview.provider import MODEL, personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import implementation
from tests.fakes import Decisions, Provider, cancel_while_reader_blocks
from tests.repos import make_repo, run


def report(**updates):
    return json.dumps(dict(kind='implement', status='changed', summary='Updated shipping',
                           changed_paths=['file.txt'], checks=[dict(command='test', outcome='passed')],
                           limitations=[]) | updates)


class ReportTests(unittest.TestCase):
    def test_strict_report(self):
        def decode(text):
            return verdicts.implementation_report(Reply(text, MODEL, 'end_turn'))

        self.assertEqual(decode(report()), json.loads(report()))
        invalid = [report(kind='delegate'), report(status='unknown'), report(extra=True),
                   report(summary=' '), report(summary='\ud800'), report(summary='x' * 65537),
                   report(changed_paths=['a', 'a']), report(changed_paths=['src/../file']),
                   report(changed_paths=['./file']), report(changed_paths=[2]),
                   report(checks=[dict(command='', outcome='passed')]),
                   report(checks=[dict(command='x', outcome='unknown')]),
                   report(checks=[dict(command='x', outcome='passed', extra=1)]),
                   report(checks=[]), report(checks=[dict(command='x', outcome='not_run')]),
                   report(status='partial'), report(limitations=[' ']), report(limitations=None),
                   report().replace('"command":', '"command": "ignored", "command":'),
                   report() + report(), report() + ' ' * (1024 * 1024), '[' * 2000]
        for i, text in enumerate(invalid):
            with self.subTest(case=i), self.assertRaises(Blocked):
                decode(text)
        with self.assertRaises(Blocked):
            verdicts.implementation_report(Reply(report(), MODEL, 'cancelled'))


class PersonalEditor(Provider):
    def __init__(self):
        super().__init__()
        self.status = personal_status()
        self.text = report()
        self.after_send = self.after_stop = lambda: None
        self.launches = 0
        self.startup_error = self.partial_write = False

    @contextmanager
    def launch(self, root, destination, authorized):
        if not authorized():
            raise Blocked('authorization_withdrawn')
        self.launches += 1
        if self.startup_error:
            raise Blocked('provider_startup_failed')
        try:
            yield self
        finally:
            self.shutdown()
            self.after_stop()

    def run_turn(self, process, destination, package, authorized, mark_submitted,
                 *, heartbeat, ask_permission, on_sent):
        self.before_prompt()
        if not authorized() or not mark_submitted() or not authorized():
            raise Blocked('authorization_withdrawn')
        self.package = package
        if self.partial_write:
            raise Blocked('acp_transport_failed')
        self.prompt_count += 1
        on_sent()
        self.authorized = authorized
        self.heartbeat = heartbeat
        self.ask_permission = ask_permission
        self.after_send()
        self.started.set()
        if self.silent and not self.stop.wait(5):
            raise TimeoutError
        self.before_return()
        return Reply(self.text, MODEL, 'end_turn')


class ImplementationTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.root = make_repo(base / 'repo')
        self.host = Host(self.root, None, None, False)
        self.path = self.root / 'file.txt'
        self.provider = PersonalEditor()
        self.service = Service(Store(base / 'private/state'), self.provider)
        self.cancel = Event()
        self.ask = Decisions('accept')

    def execute(self, **overrides):
        return self.service.execute(self.host, implementation(**overrides), self.ask, self.cancel)

    def test_shipping_handoff(self):
        (self.root / 'notes').write_text('unrelated material')
        provider = self.provider
        provider.after_send = lambda: self.path.write_text('shipping above €50')
        terms = PlanTerms('Private checkout plan', 'Shipping only', 'Shipping tests pass')
        plan_id = self.service.authorize_plan(self.host, terms, 'shipping', None, self.ask, self.cancel)['plan_id']
        out = self.execute(plan=plan_id, task_id='private-key', purpose='Implement free shipping above €50')
        self.assertEqual((out.state, out.route, out.decision), ('complete', 'external', 'reported'))
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
        self.assertEqual(out.details['report'], json.loads(report()))
        self.assertTrue(out.metadata['possibly_disclosed'])
        self.assertTrue(provider.terminated)
        self.assertNotIn(b'unrelated material', provider.package.prompt)
        for private in (plan_id, 'private-key', terms.name, terms.scope, terms.completion):
            self.assertNotIn(private.encode(), provider.package.prompt)
        self.assertEqual(provider.prompt_count, 1)
        recent = self.service.manage(self.host, 'status', self.fail)['recent']
        self.assertEqual((recent[0]['id'], recent[0]['state']), (out.receipt_id, 'complete'))

    def test_single_task_enrollment(self):
        self.provider.after_send = lambda: self.path.write_text('shipping')
        out = self.execute()
        self.assertEqual(out.decision, 'reported')
        self.assertEqual(len(self.ask.forms), 1)
        self.assertIn('implementation', self.ask.forms[0].scopes)

    def test_unchanged_and_skipped_checks(self):
        for i, checks in enumerate(([], [dict(command='test', outcome='not_run')])):
            self.provider.text = report(status='unchanged', summary='Already implemented', changed_paths=[],
                                        checks=checks, limitations=['No runner available'])
            out = self.execute(task_id=str(i))
            self.assertEqual(out.decision, 'reported')
            self.assertEqual(out.details['observation']['changed_paths'], [])

    def test_report_and_observation_must_agree(self):
        for i, (text, reason) in enumerate((
                (report(), 'path_mismatch'),
                (report(changed_paths=[]), 'status_mismatch'),
                (report(status='unchanged'), 'path_mismatch'),
                (report(status='partial', changed_paths=[], limitations=['Needs another path']), 'partial'),
                (report(status='unchanged', changed_paths=[], checks=[dict(command='test', outcome='failed')]),
                 'check_failed'), ('no json', 'invalid_report'))):
            with self.subTest(case=i):
                self.provider.text = text
                out = self.execute(task_id=str(i))
                self.assertIsNone(out.decision)
                self.assertIn(reason, out.limitations)
                self.assertTrue(out.details['observation']['complete'])

    def test_extra_edit_at_shutdown(self):
        self.provider.after_send = lambda: self.path.write_text('new')
        self.provider.after_stop = lambda: (self.root / 'extra').write_text('late')
        out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIn('unexpected_changes', out.limitations)
        self.assertEqual(out.details['observation']['unexpected_paths'], ['extra'])

    def test_overlap_before_enrollment(self):
        self.path.write_text('included')
        out = self.execute()
        self.assertIn('existing_edits', out.limitations)
        self.assertEqual(out.details['overlap'], ['file.txt'])
        self.assertFalse(self.ask.forms)
        self.assertEqual(self.provider.launches, 0)
        self.assertIsNone(out.receipt_id)
        self.provider.after_send = lambda: self.path.write_text('included plus more')
        self.assertEqual(self.execute(include_existing=('file.txt',)).decision, 'reported')

    def test_consent_drift(self):
        self.ask = lambda _: self.path.write_text('stale') and 'accept'
        out = self.execute()
        self.assertIn('inputs_changed', out.limitations)
        self.assertIsNone(out.receipt_id)
        self.assertEqual(self.provider.launches, 0)

    def test_drift_before_send(self):
        self.provider.before_prompt = lambda: self.path.write_text('drift')
        out = self.execute()
        self.assertEqual(self.provider.prompt_count, 0)
        self.assertTrue(out.metadata['possibly_disclosed'])
        self.assertIsNone(out.decision)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])

    def test_timeout_after_edit(self):
        provider = self.provider
        path = self.path

        def timeout():
            path.write_text('partial')
            raise Blocked('acp_timeout')

        provider.after_send = timeout
        out = self.execute()
        self.assertIsNone(out.decision)
        self.assertNotEqual(out.route, 'native')
        self.assertEqual(path.read_text(), 'partial')
        self.assertIn('acp_timeout', out.limitations)
        self.assertTrue(out.metadata['possible_changes'])
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
        duplicate = self.execute()
        self.assertIsNotNone(out.receipt_id)
        self.assertEqual(duplicate.receipt_id, out.receipt_id)
        self.assertIn('uncertain', duplicate.limitations)
        self.assertNotIn('report', duplicate.details)
        self.assertEqual(provider.prompt_count, 1)

    def test_competing_calls(self):
        outcomes = []

        def compete():
            outcomes.append(self.execute())
            outcomes.append(self.execute(task_id='other'))

        self.provider.after_stop = compete
        out = self.execute()
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(outcomes[0].receipt_id, out.receipt_id)
        self.assertIn('submitted', outcomes[0].limitations)
        self.assertIn('writer_busy', outcomes[1].limitations)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_watchdog_and_late_reply(self):
        for action in ('cancel', 'disable', 'loss'):
            with self.subTest(action=action):
                self.provider.silent = True
                self.provider.after_send = lambda: self.path.write_text('edit ' + action)
                results = []
                thread = Thread(target=lambda: results.append(self.execute(
                    include_existing=('file.txt',), task_id=action)))
                thread.start()
                try:
                    self.assertTrue(self.provider.started.wait(4))
                    if action == 'cancel':
                        self.cancel.set()
                    elif action == 'disable':
                        self.service.manage(self.host, 'disable_implementation', self.fail)
                        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
                    else:
                        self.provider.status = personal_status(('provider_unavailable',))
                    self.assertTrue(self.provider.stop.wait(2))
                finally:
                    thread.join(6)
                out, = results
                self.assertIsNone(out.decision)
                self.assertNotIn('report', out.details)
                self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
                self.cancel.clear()
                self.provider.stop.clear()
                self.provider.started.clear()

    def test_startup_and_partial_write(self):
        for attr in ('startup_error', 'partial_write'):
            with self.subTest(attr=attr):
                setattr(self.provider, attr, True)
                out = self.execute(task_id=attr)
                setattr(self.provider, attr, False)
                self.assertIsNone(out.decision)
                self.assertIsNotNone(out.receipt_id)
                self.assertTrue(out.metadata['possibly_disclosed'])
                self.assertFalse(out.metadata['prompt_sent'])
                self.assertTrue(out.details['observation']['complete'])
        self.assertEqual(self.provider.prompt_count, 0)

    def test_shutdown_failure(self):
        def fail():
            raise TimeoutError

        self.provider.after_send = lambda: self.path.write_text('edit')
        self.provider.after_stop = fail
        out = self.execute()
        self.assertIn('shutdown_failed', out.limitations)
        self.assertIsNone(out.decision)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])

    def test_read_refusal_explains_suppressed_enrollment(self):
        self.service.manage(self.host, 'enable', Decisions('decline'))
        out = self.execute()
        self.assertEqual(out.limitations, ('declined',))
        self.assertIsNone(out.receipt_id)
        self.assertEqual(self.provider.launches, 0)
        self.assertEqual(self.ask.forms, [])

    def test_missing_exit_status_prevents_completion(self):
        del self.provider.exit_status
        self.provider.text = report(status='unchanged', changed_paths=[])
        out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIn('shutdown_failed', out.limitations)

    def test_guard_status(self):
        self.provider.text = report(status='unchanged', changed_paths=[])
        for code in (-9, 1, None, 241, 247):
            with self.subTest(code=code):
                self.provider.exit_status = code
                out = self.execute(task_id=str(code))
                self.assertEqual(out.decision, 'reported' if code in (241, 247) else None)
                if code not in (241, 247):
                    self.assertIn('shutdown_failed', out.limitations)

    def test_observation_failure(self):
        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(changes, 'observe', side_effect=OSError):
            out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIn('observation_failed', out.limitations)
        self.assertFalse(out.details['observation']['complete'])

    def test_truncated_observation(self):
        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(changes, 'MAX_RESPONSE', 200):
            out = self.execute()
        self.assertIsNone(out.decision)
        self.assertTrue(out.details['observation']['truncated'])

    def test_failed_finish(self):
        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(self.service.ledger, 'finish', return_value=False):
            out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIn('receipt_failed', out.limitations)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
        self.assertEqual(self.execute().receipt_id, out.receipt_id)

    def test_permissions_use_stable_checkout_after_send(self):
        checks = []

        def edit():
            self.path.write_text('expected edit')
            checks.append(self.provider.authorized())
            run(self.root, 'add', 'file.txt')
            checks.append(self.provider.authorized())

        self.provider.after_send = edit
        out = self.execute()
        self.assertEqual(checks, [True, False])
        self.assertIsNone(out.decision)
        self.assertIn('index_changed', out.details['observation']['limitations'])

    def test_release_failure_keeps_receipt_and_observation(self):
        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(self.service.ledger, 'release', side_effect=OSError):
            out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIsNotNone(out.receipt_id)
        self.assertIn('receipt_failed', out.limitations)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
        self.assertTrue(out.metadata['possible_changes'])

    def test_revoke_without_status_lookup(self):
        def revoke():
            self.path.write_text('edit')
            self.service.store.disable_implementation(resolve(self.root, None).key)

        self.provider.after_send = revoke
        out = self.execute()
        self.assertIsNone(out.decision)
        self.assertIn('revoked', self.execute().limitations)
        self.assertNotIn('report', out.details)

    def test_single_task_staging_during_finalization(self):
        ledger = self.service.ledger
        finish = ledger.finish

        def stage_before_commit(*args, **kwargs):
            run(self.root, 'add', 'file.txt')
            return finish(*args, **kwargs)

        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(ledger, 'finish', stage_before_commit):
            out = self.execute()
        self.assertIsNone(out.decision)
        self.assertNotIn('report', out.details)
        self.assertNotIn('report_digest', out.metadata)
        self.assertIn('index_changed', out.details['observation']['limitations'])
        self.assertIn('uncertain', self.execute().limitations)

    def test_cancel_during_final_authorization(self):
        def cancel_on_final_check(_, *, resolved=None):
            if self.provider.terminated:
                self.cancel.set()
            return True

        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(changes, 'stable', cancel_on_final_check):
            out = self.execute()
        self.assertIn('cancelled', out.limitations)
        self.assertIsNone(out.decision)
        self.assertNotIn('report', out.details)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])

    def test_cancel_while_reader_blocks_finish(self):
        ledger = self.service.ledger
        finish = ledger.finish

        def blocked_finish(*args, **kwargs):
            return cancel_while_reader_blocks(self.service.store.path, self.cancel, finish, *args, **kwargs)

        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(ledger, 'finish', blocked_finish):
            out = self.execute()
        self.assertIn('cancelled', out.limitations)
        self.assertIsNone(out.decision)
        self.assertNotIn('report', out.details)
        self.assertNotIn('report_digest', out.metadata)
        self.cancel.clear()
        self.assertIn('uncertain', self.execute().limitations)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_cancel_inside_receipt_transaction(self):
        ledger = self.service.ledger
        recover = ledger._recover

        def cancel_before_update(con, row):
            state = recover(con, row)
            if state == 'submitted' and con.in_transaction:
                self.cancel.set()
            return state

        self.provider.after_send = lambda: self.path.write_text('edit')
        with patch.object(ledger, '_recover', cancel_before_update):
            out = self.execute()
        self.assertTrue(self.cancel.is_set())
        self.assertIsNone(out.decision)
        self.assertIn('cancelled', out.limitations)
        self.assertNotIn('report', out.details)
        self.assertNotIn('report_digest', out.metadata)
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
        self.cancel.clear()
        duplicate = self.execute()
        self.assertEqual(duplicate.receipt_id, out.receipt_id)
        self.assertIn('uncertain', duplicate.limitations)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_partial_delivery_is_uncertain(self):
        self.provider.partial_write = True
        out = self.execute()
        self.assertIn('delivery_unconfirmed', out.limitations)
        self.assertIsNone(out.decision)
        self.assertEqual(self.execute().receipt_id, out.receipt_id)
        self.assertEqual(self.provider.launches, 1)
