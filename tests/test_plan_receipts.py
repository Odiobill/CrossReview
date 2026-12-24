"""Plan handoff identity and local history across sessions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
import json
import multiprocessing as mp
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked, Host
from crossreview.mcp import MAX_OUTPUT, _result
from crossreview.plans import PlanTerms
from crossreview.provider import personal_destination, personal_status
from crossreview.receipts import Ledger
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import implementation
from tests.fakes import Decisions, Provider, cancel_while_reader_blocks
from tests.repos import link, make_repo, run
from tests.test_edit_receipts import ANSWER, PACKAGE, reserve_until_exit


class PlanReceipts(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.repo = resolve(make_repo(self.home / 'repo'), None)
        self.host = Host(self.repo.root, None, 'main', False)
        provider = Provider()
        provider.status = personal_status()
        self.store = Store(self.home / 'private/state')
        self.service = Service(self.store, provider)
        self.ledger = self.service.ledger
        self.job = implementation(plan=self.authorize('Checkout'), write_paths=('file.txt', 'new.txt'))
        self.grant = self.store.edit_status(self.repo.key, personal_destination())

    def authorize(self, name, request=None, repo=None):
        terms = PlanTerms(name, 'Shipping only', 'Shipping tests pass')
        return self.service.authorize_plan(self.host, terms, request or name, (repo or self.repo).worktree_id,
                                           Decisions('accept'), Event())['plan_id']

    def claim(self, job, ledger=None, repo=None):
        return (ledger or self.ledger).claim_edit(self.grant, repo or self.repo, job, PACKAGE, 'before')

    def disable_during_inspection(self, query, *args):
        inspecting, resume = Event(), Event()
        other = Store(self.store.path)

        def delayed_resolve(root, worktree_id):
            inspecting.set()
            if not resume.wait(10):
                raise TimeoutError('inspection was never released')
            return resolve(root, worktree_id)

        with patch('crossreview.plans.resolve', delayed_resolve), ThreadPoolExecutor(2) as pool:
            status = pool.submit(query, self.repo, *args)
            try:
                self.assertTrue(inspecting.wait(5))
                disable = pool.submit(other.disable_implementation, self.repo.key)
                disable.result(timeout=1)
                self.assertFalse(other.current(self.grant))
            finally:
                resume.set()
            return status.result(timeout=5)

    def test_active_inspection_allows_immediate_disable(self):
        result = self.disable_during_inspection(self.ledger.active_plans)
        self.assertEqual(result, dict(active_plans=[], active_plans_truncated=False))

    def test_history_inspection_allows_immediate_disable(self):
        result = self.disable_during_inspection(self.ledger.plan_status)
        plan, = result['plans']
        self.assertEqual(plan['state'], 'invalidated')
        self.assertFalse(plan['applicable'])

    def test_task_inspection_allows_immediate_disable(self):
        owner = self.claim(self.job)
        result = self.disable_during_inspection(self.ledger.plan_status, self.job.plan)
        self.assertEqual(result['state'], 'invalidated')
        self.assertFalse(result['applicable'])
        self.assertEqual(result['tasks'][0]['state'], 'revoked')
        self.ledger.release(owner)

    def test_plan_claim_once(self):
        barrier = Barrier(2)

        def reserve(ledger):
            barrier.wait(timeout=10)
            return self.claim(self.job, ledger)

        with ThreadPoolExecutor(2) as pool:
            claims = list(pool.map(reserve, (self.ledger, Ledger(Store(self.store.path)))))
        self.assertEqual(sum(c.owner for c in claims), 1)
        self.assertEqual(len({c.id for c in claims}), 1)
        with self.store.transaction() as con:
            row, = con.execute("SELECT id, plan_id, task_id, write_paths FROM plan_tasks")
            self.assertEqual(row[:3], (claims[0].id, self.job.plan, 'task-1'))
            self.assertEqual(json.loads(row[3]), ['file.txt', 'new.txt'])
        for claim in claims:
            self.ledger.release(claim)
        reordered = replace(self.job, write_paths=('new.txt', 'file.txt'))
        self.assertEqual(self.claim(reordered).id, claims[0].id)
        for change in (dict(write_paths=('file.txt',)), dict(purpose='different')):
            with self.assertRaisesRegex(Blocked, 'task_conflict'):
                self.claim(replace(self.job, **change))
        correction = self.claim(replace(self.job, task_id='task-1-fix-1'))
        self.assertTrue(correction.owner)
        self.ledger.release(correction)

    def test_independent_namespaces(self):
        for plan in (self.job.plan, self.authorize('Billing'), None):
            claim = self.claim(replace(self.job, plan=plan))
            self.assertTrue(claim.owner)
            self.ledger.release(claim)
        self.assertEqual(len(self.ledger.recent(self.repo.key)), 3)

    def test_no_unauthorized_or_unsafe_link(self):
        for job in (replace(self.job, plan='old label'), replace(self.job, plan='pl_' + '0' * 32),
                    replace(self.job, task_id='a\nb'), replace(self.job, task_id='password=secretvalue'),
                    replace(self.job, task_id='a' * 8192)):
            with self.subTest(job=job.task_id[:12]), self.assertRaises(Blocked):
                self.claim(job)
        self.assertEqual(self.ledger.recent(self.repo.key), [])

    def test_rollback_failed_link(self):
        with self.store.transaction() as con:
            con.execute("""CREATE TRIGGER fail_link BEFORE INSERT ON plan_tasks
                           BEGIN SELECT RAISE(ABORT, 'no links'); END""")
        with self.assertRaises(Blocked):
            self.claim(self.job)
        self.assertIsNone(self.ledger.lookup_edit(self.repo, self.job))
        self.assertEqual(self.ledger.recent(self.repo.key), [])

    def seed_legacy(self, job):
        # Positional v1 receipt created by the old client. No plan link exists.
        identity = sha256(json.dumps(['implementation-v1', self.repo.key, job.task_id]).encode()).hexdigest()
        scope = sha256(json.dumps(asdict(job), sort_keys=True).encode()).hexdigest()
        with self.store.transaction() as con:
            con.execute("""INSERT INTO receipts VALUES ('legacy', ?, ?, ?, '', '', '', '', '[]', '',
                        0, 1, 2, 'complete', 'external', NULL, '', 0, '', NULL, NULL, NULL)""",
                        (self.repo.key, identity, scope))
            con.execute("INSERT INTO edit_receipts VALUES ('legacy', 0, ?)", (self.repo.worktree_id,))

    def test_historical_duplicate(self):
        job = implementation(plan='private label', task_id='private legacy key',
                             worktree_id=self.repo.worktree_id)
        self.seed_legacy(job)
        prior = self.ledger.lookup_edit(self.repo, job)
        self.assertEqual((prior.id, prior.owner, prior.state), ('legacy', False, 'complete'))
        self.assertEqual(self.claim(job), prior)
        for change in (dict(plan=None), dict(plan='different'), dict(purpose='different')):
            with self.assertRaisesRegex(Blocked, 'task_conflict'):
                self.claim(replace(job, **change))
        self.assertNotIn(b'private legacy key', self.store.path.read_bytes())
        self.assertNotIn(b'private label', self.store.path.read_bytes())
        with self.assertRaises(Blocked):
            self.claim(replace(job, task_id='unissued'))

    def test_older_client_used_an_issued_id_as_free_text(self):
        job = implementation(plan=self.job.plan, worktree_id=self.repo.worktree_id)
        self.seed_legacy(job)
        self.assertEqual(self.claim(job).id, 'legacy')
        self.assertEqual(self.ledger.plan_status(self.repo, job.plan)['tasks'], [])

    def test_cancel_while_reader_blocks_completion(self):
        cancel = Event()
        fields = dict(plan_id=self.job.plan)
        with self.assertRaisesRegex(Blocked, 'cancelled'):
            cancel_while_reader_blocks(self.store.path, cancel, self.service.manage_plan,
                                       self.host, 'complete_plan', fields, self.fail, cancel)
        self.assertEqual(self.ledger.plan_status(self.repo, self.job.plan)['state'], 'active')
        revoked = self.service.manage_plan(self.host, 'revoke_plan', fields, self.fail, cancel)
        self.assertEqual(revoked['state'], 'revoked')

    def test_terminal_race(self):
        plan = self.job.plan
        other = Ledger(Store(self.store.path))

        def complete():
            return other.close_plan(self.repo, plan, 'complete_plan')

        owner = self.claim(self.job)
        with self.assertRaisesRegex(Blocked, 'writer_busy'):
            complete()
        self.assertTrue(self.ledger.advance(owner, 'reserved', 'interrupted'))
        with self.assertRaisesRegex(Blocked, 'writer_busy'):
            complete()
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, self.repo.key))
        self.ledger.release(owner)

        crash = replace(self.job, task_id='crashed')
        parent, child = mp.Pipe()
        with parent, child:
            process = mp.Process(target=reserve_until_exit,
                                 args=(self.store.path, self.repo, self.grant, crash, child))
            process.start()
            self.addCleanup(process.join, 12)
            self.assertTrue(parent.poll(10))
            parent.recv()
            parent.send('exit')
            process.join(12)
            self.assertEqual(process.exitcode, 0)
        barrier = Barrier(2)
        racing = replace(self.job, task_id='racing')

        def race(operation):
            barrier.wait(timeout=10)
            try:
                return operation()
            except Blocked as exc:
                return exc.code

        with ThreadPoolExecutor(2) as pool:
            result, claim = pool.map(race, (complete, lambda: self.claim(racing)))
        if result == 'writer_busy':
            self.assertTrue(claim.owner)
            self.ledger.release(claim)
        else:
            self.assertEqual(result['state'], 'completed')
            self.assertEqual(claim, 'plan_inactive')
            self.assertIsNone(self.ledger.lookup_edit(self.repo, racing))
        winner = complete()
        self.assertEqual(winner['state'], 'completed')
        self.assertEqual(self.ledger.lookup_edit(self.repo, crash).state, 'interrupted')
        self.assertEqual(complete()['closed'], winner['closed'])
        after = self.ledger.close_plan(self.repo, plan, 'revoke_plan')
        self.assertEqual(after['state'], winner['state'])
        self.assertEqual(after['closed'], winner['closed'])

    def test_revocation_is_selective_after_checkout_loss(self):
        linked = resolve(link(self.repo.root, self.home / 'linked'), None)
        target = replace(self.job, plan=self.authorize('Linked', repo=linked))
        other = self.claim(self.job)
        owner = self.claim(target, repo=linked)
        for claim in (other, owner):
            self.assertTrue(self.ledger.advance(claim, 'reserved', 'submitted'))
        detail = self.ledger.plan_status(self.repo, target.plan)
        self.assertTrue(detail['applicable'])
        self.assertEqual(detail['target']['worktree_id'], linked.worktree_id)
        run(self.repo.root, 'worktree', 'remove', str(linked.root))
        detail = self.ledger.plan_status(self.repo, target.plan)
        self.assertFalse(detail['applicable'])
        self.assertTrue(detail['reason'])
        winner = self.ledger.close_plan(self.repo, target.plan, 'revoke_plan')
        self.assertEqual(winner['state'], 'revoked')
        after = self.ledger.close_plan(self.repo, target.plan, 'complete_plan')
        self.assertEqual(after['state'], winner['state'])
        self.assertEqual(after['closed'], winner['closed'])
        self.assertTrue(self.ledger.finish(other, ANSWER))
        self.ledger.release(other)
        self.assertFalse(self.ledger.finish(owner, ANSWER))
        self.assertEqual(self.ledger.lookup_edit(linked, target).state, 'revoked')
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, self.repo.key))
        self.ledger.release(owner)
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, self.repo.key))

    def test_target_change_blocks_transition(self):
        owner = self.claim(self.job)
        run(self.repo.root, 'checkout', '-qb', 'different')
        self.assertFalse(self.ledger.advance(owner, 'reserved', 'submitted'))
        run(self.repo.root, 'checkout', '-q', '-')
        self.assertTrue(self.ledger.advance(owner, 'reserved', 'submitted'))
        run(self.repo.root, 'checkout', '-q', 'different')
        self.assertFalse(self.ledger.finish(owner, ANSWER))
        self.ledger.release(owner)
        self.assertEqual(self.ledger.lookup_edit(self.repo, self.job).state, 'interrupted')

    def test_disable_and_reenable_invalidates(self):
        for disable in (self.store.disable_implementation, self.store.disable):
            plan = self.authorize(disable.__name__)
            owner = self.claim(replace(self.job, plan=plan))
            self.assertTrue(self.ledger.advance(owner, 'reserved', 'submitted'))
            disable(self.repo.key)
            form = self.store.begin(self.repo.key, personal_destination(), 'manual', True, implementation=True)
            self.grant = self.store.decide(form, 'accept')
            self.assertFalse(self.ledger.finish(owner, ANSWER))
            self.ledger.release(owner)
            status = self.ledger.close_plan(self.repo, plan, 'complete_plan')
            self.assertEqual(status['state'], 'invalidated')
            self.assertFalse(status['applicable'])
            self.assertEqual(self.ledger.active_plans(self.repo)['active_plans'], [])

    def test_history_after_reuse(self):
        first_id = self.job.plan
        original = self.claim(self.job)
        self.ledger.release(original)
        for number in range(24):
            self.ledger.release(self.claim(replace(self.job, task_id=f'additional-{number}')))
        self.ledger.close_plan(self.repo, first_id, 'complete_plan')
        second_id = self.authorize('Checkout', 'again')
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(self.claim(self.job).id, original.id)
        with self.assertRaises(Blocked):
            self.claim(replace(self.job, task_id='late'))
        second = self.claim(replace(self.job, plan=second_id))
        self.assertTrue(second.owner)
        self.ledger.release(second)
        restarted = Ledger(Store(self.store.path))
        page = restarted.plan_status(self.repo, first_id)
        self.assertEqual(page['state'], 'completed')
        self.assertFalse(page['applicable'])
        self.assertEqual(page['terms']['scope'], 'Shipping only')
        self.assertEqual(page['target']['head'], self.repo.head)
        self.assertTrue(page['next_cursor'])
        self.assertNotIn(original.id, str(page))
        tasks = list(page['tasks'])
        with self.assertRaises(Blocked):
            restarted.plan_status(self.repo, second_id, page['next_cursor'])
        while page['next_cursor']:
            page = restarted.plan_status(self.repo, first_id, page['next_cursor'])
            tasks.extend(page['tasks'])
        self.assertEqual(len({t['receipt_id'] for t in tasks}), 25)
        self.assertEqual(len(tasks), 25)
        self.assertEqual(tasks[-1]['receipt_id'], original.id)
        self.assertEqual(tasks[-1]['task_id'], 'task-1')
        self.assertEqual(tasks[-1]['write_paths'], ['file.txt', 'new.txt'])
        self.assertEqual(tasks[-1]['state'], 'interrupted')
        for raw in ('private prompt', 'private source', 'Update file', 'Edited text', 'private report'):
            self.assertNotIn(raw, str(tasks))

    def test_large_history_pages_fit_mcp_without_losing_paths(self):
        paths = tuple(f'{n:04}-' + 'é' * 40 + 'x' * 140 for n in range(4000))
        receipts = []
        for n in range(10):
            owner = self.claim(replace(self.job, task_id=f'large-{n}', write_paths=paths))
            receipts.append(owner.id)
            self.ledger.release(owner)

        seen = []
        cursor = None
        while True:
            page = self.ledger.plan_status(self.repo, self.job.plan, cursor)
            frame = json.dumps(dict(jsonrpc='2.0', id=1, result=_result(page, False))).encode() + b'\n'
            self.assertLessEqual(len(frame), MAX_OUTPUT)
            self.assertTrue(page['tasks'])
            for task in page['tasks']:
                self.assertEqual(tuple(task['write_paths']), paths)
                seen.append(task['receipt_id'])
            cursor = page['next_cursor']
            if cursor is None:
                break
            self.assertEqual(cursor, seen[-1])
            self.assertLess(len(seen), len(receipts))
        self.assertEqual(seen, receipts[::-1])

    def test_stable_repository_pages(self):
        other = resolve(make_repo(self.home / 'other'), None)
        self.ledger.release(self.claim(self.job))
        summary, = self.ledger.active_plans(self.repo)['active_plans']
        self.assertEqual(summary['last_task']['state'], 'interrupted')
        self.assertEqual(summary['name'], 'Checkout')
        self.assertNotIn('terms', summary)
        plans = [self.job.plan] + [self.authorize(f'Plan {i}') for i in range(21)]
        self.assertTrue(self.ledger.active_plans(self.repo)['active_plans_truncated'])
        page = self.ledger.plan_status(self.repo)
        cursor = page['next_cursor']
        self.assertTrue(cursor)
        for bad in (cursor, 'invalid', '', 3):
            with self.assertRaises(Blocked):
                self.ledger.plan_status(other, cursor=bad)
        with self.assertRaises(Blocked):
            self.ledger.plan_status(other, self.job.plan)
        with self.assertRaises(Blocked):
            self.ledger.close_plan(other, self.job.plan, 'revoke_plan')
        with self.assertRaises(Blocked):
            self.ledger.close_plan(self.repo, self.job.plan, 'other')
        self.authorize('After page one')
        seen = list(page['plans'])
        while page['next_cursor']:
            page = self.ledger.plan_status(self.repo, cursor=page['next_cursor'])
            seen.extend(page['plans'])
        self.assertEqual([p['plan_id'] for p in seen], plans[::-1])
