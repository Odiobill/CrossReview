"""Offline writable turns with persistent plan authorization."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from crossreview import acp
from crossreview.contracts import Blocked, Host
from crossreview.implementation import execute as execute_edit
from crossreview.plans import PlanTerms
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import implementation
from tests.fakes import Decisions, cancel_while_reader_blocks
from tests.repos import link, make_repo, run
from tests.test_acp import permission
from tests.test_implementation import PersonalEditor


class PlanExecution(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.repo = resolve(make_repo(self.home / 'repo'), None)
        self.host = Host(self.repo.root, None, 'main', False)
        self.path = self.repo.root / 'file.txt'
        self.provider = PersonalEditor()
        self.cancel = Event()
        self.restart()

    def restart(self):
        self.service = Service(Store(self.home / 'private/state'), self.provider)

    def authorize(self, name='Checkout', repo=None):
        terms = PlanTerms(name, 'Shipping only', 'Shipping tests pass')
        return self.service.authorize_plan(self.host, terms, name, (repo or self.repo).worktree_id,
                                           Decisions('accept'), self.cancel)['plan_id']

    def execute(self, plan_id, *, ask_permission=None, **kwargs):
        return self.service.execute(self.host, implementation(plan=plan_id, **kwargs),
                                    self.fail, self.cancel, ask_permission=ask_permission)

    def test_no_plan_bypass(self):
        provider = self.provider

        def refused(plan, host=self.host, repo=self.repo):
            ask = Decisions('accept')
            job = implementation(plan=plan, worktree_id=repo.worktree_id)
            out = self.service.execute(host, job, ask, self.cancel)
            self.assertEqual((provider.prompt_count, ask.forms, out.route), (0, [], 'none'))
            self.assertEqual(provider.launches, 0)
            self.assertIsNone(out.receipt_id)

        refused('old label')
        plan_id = self.authorize()
        refused('pl_' + '0' * 32)
        refused(plan_id, replace(self.host, role='child'))
        refused(plan_id, replace(self.host, local_only=True))
        run(self.repo.root, 'checkout', '-qb', 'pause')
        refused(plan_id)
        run(self.repo.root, 'checkout', '-q', '-')
        linked = resolve(link(self.repo.root, self.home / 'linked'), None)
        linked_plan = self.authorize('Linked', linked)
        backup = linked.root.rename(self.home / 'original')
        shutil.copytree(backup, linked.root)
        refused(linked_plan, repo=linked)
        for action in ('complete_plan', 'revoke_plan'):
            closed = self.authorize(action)
            self.service.ledger.close_plan(self.repo, closed, action)
            refused(closed)
        self.service.store.disable_implementation(self.repo.key)
        refused(plan_id)
        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
        refused(plan_id)

    def test_unborn_branch_allows_discovery_and_revocation_only(self):
        root = self.repo.root
        run(root, 'branch', '-m', 'shipping')
        plan_id = self.authorize()
        fields = dict(plan_id=plan_id)
        run(root, 'switch', '--orphan', 'pages')
        for action in ('enable', 'enable_implementation'):
            with self.subTest(action=action), self.assertRaisesRegex(Blocked, 'repository-unavailable'):
                self.service.manage(self.host, action, self.fail)
        with self.assertRaisesRegex(Blocked, 'repository-unavailable'):
            self.authorize('New')
        with self.assertRaisesRegex(Blocked, 'repository-unavailable'):
            self.service.manage_plan(self.host, 'complete_plan', fields, self.fail, self.cancel)
        self.assertIn('repository-unavailable', self.execute(plan_id).limitations)
        with self.subTest(action='status'):
            status = self.service.manage(self.host, 'status', self.fail)
            self.assertEqual(status['registered'][self.repo.worktree_id], str(root))
            summary, = status['active_plans']
            self.assertEqual((summary['plan_id'], summary['applicable']), (plan_id, False))
        with self.subTest(action='plan_status'):
            detail = self.service.manage_plan(self.host, 'plan_status', fields, self.fail, self.cancel)
            self.assertEqual((detail['state'], detail['applicable']), ('active', False))
        closed = self.service.manage_plan(self.host, 'revoke_plan', fields, self.fail, self.cancel)
        self.assertEqual(closed['state'], 'revoked')
        run(root, 'switch', 'shipping')
        self.restart()
        self.assertIn('plan_inactive', self.execute(plan_id).limitations)
        self.assertEqual(self.provider.launches, 0)

    def test_disable_from_unborn_linked_checkout_invalidates_original_plan(self):
        linked = link(self.repo.root, self.home / 'linked')
        host = replace(self.host, primary=linked)
        run(linked, 'switch', '--orphan', 'pages')
        for action, review in (('disable_implementation', 'enabled'), ('disable', 'disabled')):
            with self.subTest(action=action):
                plan_id = self.authorize(action)
                self.service.manage(host, action, self.fail)
                self.restart()
                status = self.service.manage(self.host, 'status', self.fail)
                self.assertEqual((status['grant'], status['implementation_grant']), (review, 'disabled'))
                self.assertEqual(status['active_plans'], [])
                self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
                self.assertIn('plan_inactive', self.execute(plan_id).limitations)
                self.assertEqual(self.provider.launches, 0)

    def test_redirected_branch_blocks_plan_grant_and_reuse(self):
        root = self.repo.root
        run(root, 'branch', '-m', 'shipping')
        plan_id = self.authorize()
        run(root, 'branch', 'other')
        run(root, 'symbolic-ref', 'refs/heads/shipping', 'refs/heads/other')
        self.assertEqual(run(root, 'branch', '--show-current').strip(), b'other')
        with self.subTest('grant'), self.assertRaisesRegex(Blocked, 'unsupported_plan_ref'):
            self.authorize('New')
        with self.subTest('status'):
            self.assertFalse(self.service.ledger.plan_status(self.repo, plan_id)['applicable'])
        out = self.execute(plan_id)
        self.assertEqual((self.provider.launches, self.provider.prompt_count), (0, 0))
        self.assertIsNone(out.receipt_id)

    def test_plan_cannot_bypass_writable_entrypoint_restrictions(self):
        job = implementation(plan=self.authorize())
        for host in (replace(self.host, role='child'), replace(self.host, local_only=True)):
            out = execute_edit(self.service, host, job, self.fail, self.cancel, None)
            self.assertIn('restricted_controller', out.limitations)
            self.assertEqual(self.provider.launches, 0)

    def test_resume_after_restart(self):
        plan_id = self.authorize()
        provider = self.provider
        provider.after_send = lambda: self.path.write_text('shipping')
        first = self.execute(plan_id)
        self.assertEqual(first.decision, 'reported')
        self.restart()
        duplicate = self.execute(plan_id)
        self.assertEqual(duplicate.receipt_id, first.receipt_id)
        self.assertIn('duplicate', duplicate.limitations)
        self.assertEqual(provider.prompt_count, 1)
        self.assertNotIn(plan_id.encode(), provider.package.prompt)
        run(self.repo.root, 'commit', '-qam', 'shipping')
        provider.after_send = lambda: self.path.write_text('tested')
        second = self.execute(plan_id, task_id='tests')
        self.assertEqual(second.decision, 'reported')
        self.assertEqual(provider.prompt_count, 2)

    def test_current_handoff_only(self):
        plan_id = self.authorize()
        self.path.write_text('local edit')
        self.provider.after_send = lambda: self.path.write_text('included and updated')
        first = self.execute(plan_id, include_existing=('file.txt',))
        self.assertEqual(first.decision, 'reported', first)
        self.restart()
        second = self.execute(plan_id, task_id='next')
        self.assertEqual(second.details['overlap'], ['file.txt'])
        self.assertIsNone(second.receipt_id)
        for key, change in (
                ('head', lambda: run(self.repo.root, 'commit', '--allow-empty', '-qm', 'next')),
                ('index', lambda: run(self.repo.root, 'add', 'file.txt')),
                ('working', lambda: self.path.write_text('late change'))):
            with self.subTest(key=key):
                self.provider.before_prompt = change
                out = self.execute(plan_id, task_id=key, include_existing=('file.txt',))
                self.assertIsNotNone(out.receipt_id)
                self.assertFalse(out.metadata['prompt_sent'])
                self.assertEqual(self.provider.prompt_count, 1)

    def revoke(self, plan_id):
        return self.service.ledger.close_plan(self.repo, plan_id, 'revoke_plan')

    def test_withdrawal_wins(self):
        provider = self.provider
        plan_id = self.authorize()

        def intercept(root, dest, launch):
            def authorize():
                ready = launch.authorize()
                self.revoke(plan_id)
                return ready
            return provider.launch(root, dest, replace(launch, authorize=authorize))

        with patch.object(self.service, 'launch', intercept):
            out = self.execute(plan_id)
        self.assertIsNotNone(out.receipt_id)
        self.assertEqual(provider.launches, 0)
        self.assertFalse(out.metadata['possible_changes'])

        plan_id = self.authorize('Submission')
        provider.before_prompt = lambda: self.revoke(plan_id)
        out = self.execute(plan_id)
        self.assertTrue(out.metadata['possible_changes'])
        self.assertIsNone(out.decision)
        self.assertEqual(provider.prompt_count, 0)
        self.assertIn('revoked', self.execute(plan_id).limitations)

    def test_cancel_during_submission(self):
        plan_id = self.authorize()
        ledger = self.service.ledger
        advance = ledger.advance

        def blocked(claim, stage, target, **kwargs):
            if target == 'submitted':
                return cancel_while_reader_blocks(self.service.store.path, self.cancel, advance,
                                                  claim, stage, target, **kwargs)
            return advance(claim, stage, target, **kwargs)

        with patch.object(ledger, 'advance', blocked):
            out = self.execute(plan_id)
        self.assertIn('cancelled', out.limitations)
        self.assertEqual(self.provider.prompt_count, 0)
        self.assertIn('interrupted', self.execute(plan_id).limitations)

    def test_permission_response_after_revoke(self):
        plan_id = self.authorize()
        other = self.authorize('Other')
        provider = self.provider
        responses = []
        forms = []

        class Transport:
            deadline = monotonic() + 10

            def remaining(self):
                return self.deadline - monotonic()

            def send(self, message, *, before_write):
                before_write()
                responses.append(message['result']['outcome'])

        def request_permission():
            self.path.write_text('edit ' + str(len(forms)))
            message = permission(1, dict(toolCallId='run', title='Run tests'))['message']
            acp._permission(Transport(), message, {}, provider.ask_permission,
                            provider.authorized, provider.heartbeat, {})

        def allow_once(details, deadline, current):
            self.revoke(plan_id if forms else other)
            forms.append(current())
            return 'accept'

        provider.after_send = request_permission
        first = self.execute(plan_id, ask_permission=allow_once)
        self.assertEqual(first.decision, 'reported')
        self.assertEqual(responses, [dict(outcome='selected', optionId='once')])
        out = self.execute(plan_id, task_id='late', ask_permission=allow_once, include_existing=('file.txt',))
        self.assertEqual(forms, [True, False])
        self.assertEqual(len(responses), 1)
        self.assertIsNone(out.decision)
        self.assertTrue(out.metadata['possible_changes'])
        self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])

    def test_monitor_stops_staging_during_startup(self):
        plan_id = self.authorize()
        stopped = []

        def wait_before_prompt():
            self.path.write_text('startup edit')
            run(self.repo.root, 'add', 'file.txt')
            stopped.append(self.provider.stop.wait(2))

        self.provider.before_prompt = wait_before_prompt
        out = self.execute(plan_id)
        self.assertEqual(stopped, [True])
        self.assertEqual(self.provider.prompt_count, 0)
        self.assertIn('index_changed', out.details['observation']['limitations'])
        self.assertIn('interrupted', self.execute(plan_id).limitations)

    def test_monitor_stops_silent_writer(self):
        for action in ('revoke', 'branch', 'index', 'disable_implementation', 'disable'):
            with self.subTest(action=action), ThreadPoolExecutor(1) as pool:
                plan_id = self.authorize(action)
                provider = self.provider
                provider.stop.clear()
                provider.started.clear()
                provider.silent = True
                provider.after_send = lambda: self.path.write_text(action)
                future = pool.submit(self.execute, plan_id, include_existing=('file.txt',))
                try:
                    self.assertTrue(provider.started.wait(5))
                    if action == 'revoke':
                        self.revoke(plan_id)
                    elif action == 'branch':
                        run(self.repo.root, 'checkout', '-qb', 'different')
                    elif action == 'index':
                        run(self.repo.root, 'add', 'file.txt')
                    else:
                        self.service.manage(self.host, action, self.fail)
                        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
                    self.assertTrue(provider.stop.wait(2))
                    self.assertFalse(provider.heartbeat())
                finally:
                    provider.stop.set()
                    out = future.result(5)
                    if action == 'branch':
                        run(self.repo.root, 'checkout', '-q', '-')
                self.assertIsNone(out.decision)
                self.assertTrue(out.metadata['possible_changes'])
                self.assertNotIn('report', out.details)
                self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
                if action == 'index':
                    self.assertIn('index_changed', out.details['observation']['limitations'])

    def test_finalization_after_withdrawal(self):
        ledger = self.service.ledger
        finish = ledger.finish

        for action in ('revoke', 'cancel', 'head', 'index', 'branch'):
            with self.subTest(action=action):
                self.cancel.clear()
                plan_id = self.authorize(action)
                self.provider.after_send = lambda: self.path.write_text(action)

                def blocked(*args, **kwargs):
                    if action == 'cancel':
                        return cancel_while_reader_blocks(self.service.store.path, self.cancel, finish,
                                                          *args, **kwargs)
                    if action == 'revoke':
                        self.revoke(plan_id)
                    elif action == 'head':
                        run(self.repo.root, 'commit', '--allow-empty', '-qm', 'late commit')
                    elif action == 'index':
                        run(self.repo.root, 'add', 'file.txt')
                    else:
                        run(self.repo.root, 'checkout', '-qb', 'other')
                    return finish(*args, **kwargs)

                with patch.object(ledger, 'finish', blocked):
                    out = self.execute(plan_id, include_existing=('file.txt',))
                self.assertIsNone(out.decision)
                self.assertTrue(out.metadata['possible_changes'])
                self.assertNotIn('report', out.details)
                self.assertNotIn('report_digest', out.metadata)
                self.assertEqual(out.details['observation']['changed_paths'], ['file.txt'])
                if action == 'index':
                    self.assertIn('index_changed', out.details['observation']['limitations'])
                prior = self.execute(plan_id, include_existing=('file.txt',))
                self.assertIn('revoked' if action == 'revoke' else 'uncertain', prior.limitations)
