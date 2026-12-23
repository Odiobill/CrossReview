"""Writable task identity, checkout exclusion and crash recovery."""

from dataclasses import replace
import multiprocessing as mp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from crossreview.contracts import Blocked, Host, Outcome, parse
from crossreview.provider import personal_destination
from crossreview.receipts import Ledger
from crossreview.repository import resolve
from crossreview.screen import Package
from crossreview.service import Service
from crossreview.state import Store
from tests.fakes import Provider
from tests.repos import link, make_repo

REQUEST = dict(kind='implement', origin='user', target_mode='working', task_id='private-id',
               plan='private plan', purpose='private brief', deliverable='private result',
               criteria=['private criterion'], write_paths=['file.txt', 'new.txt'],
               include_existing=['file.txt', 'new.txt'], context_paths=['a', 'b'])
PACKAGE = Package(b'private prompt', {'file.txt': b'private source'}, 'package-digest')
ANSWER = Outcome('complete', 'external', 'reported', (), (), None,
                 details={'report': {'summary': 'private report'}})


def reserve_until_exit(path, repo, grant, job, pipe):
    ledger = Ledger(Store(path))
    with ledger.writer(repo):
        pipe.send(ledger.claim_edit(grant, repo, job, PACKAGE, 'before'))
        if pipe.poll(10) and pipe.recv() == 'exit':
            os._exit(0)  # Simulate loss before launch, without cleanup.


def revoke_then_exit(path, repo, grant, job, release):
    store = Store(path)
    ledger = Ledger(store)
    with ledger.writer(repo):
        owner = ledger.claim_edit(grant, repo, job, PACKAGE, 'before')
        store.disable_implementation(repo.key)
        if ledger.lookup_edit(repo, job).state != 'revoked':
            raise AssertionError('live edit was not revoked')
        if release:
            ledger.release(owner)


class EditReceiptTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.host = Host(make_repo(self.home / 'repo'), None, 'main', False)
        self.repo = resolve(self.host.primary, None)
        self.job = parse('delegate', REQUEST, self.host)
        self.store = Store(self.home / 'private/state')
        self.ledger = Ledger(self.store)
        self.grant = self.enable()

    def enable(self):
        form = self.store.begin(self.repo.key, personal_destination(), 'manual', True, implementation=True)
        return self.store.decide(form, 'accept')

    def test_stable_task_identity(self):
        ledger = self.ledger
        self.assertIsNone(ledger.lookup_edit(self.repo, self.job))
        first = ledger.claim_edit(self.grant, self.repo, self.job, PACKAGE, 'before')
        self.assertTrue(first.owner)
        self.assertTrue(ledger.advance(first, 'reserved', 'submitted'))
        (self.repo.root / 'file.txt').write_text('private edit')
        self.assertTrue(ledger.finish(first, ANSWER))
        restarted = Ledger(Store(self.store.path))
        for index, request_id in enumerate((None, 'shared', 'shared')):
            host = replace(self.host, request_id=request_id)
            args = dict(REQUEST, worktree_id=self.repo.worktree_id)
            for name in ('write_paths', 'context_paths', 'include_existing'):
                args[name] = args[name][::-1]
            job = parse('delegate', args, host)
            duplicate = restarted.lookup_edit(self.repo, job)
            self.assertEqual(duplicate.id, first.id)
            self.assertFalse(duplicate.owner)
            self.assertEqual(duplicate.state, 'complete')
            changed = Package(b'after', {}, 'different')
            self.assertEqual(restarted.claim_edit(self.grant, self.repo, job, changed, 'after'), duplicate)
            fresh = parse('delegate', dict(args, task_id=f'fresh-{index}'), host)
            claim = restarted.claim_edit(self.grant, self.repo, fresh, changed, 'after')
            self.assertTrue(claim.owner)
            restarted.release(claim)
        for value in (b'private prompt', b'private brief', b'private result', b'private source',
                      b'private edit', b'private report', b'private criterion', b'private plan', b'private-id'):
            self.assertNotIn(value, self.store.path.read_bytes())

    def test_task_conflict(self):
        ledger = self.ledger
        ledger.claim_edit(self.grant, self.repo, self.job, PACKAGE, 'before')
        for change in (dict(plan='other'), dict(purpose='other'), dict(criteria=('other',)),
                       dict(deliverable='other'), dict(write_paths=('file.txt', 'new.txt', 'added')),
                       dict(context_paths=('b',)), dict(include_existing=())):
            with self.subTest(change=change):
                changed = replace(self.job, **change)
                with self.assertRaisesRegex(Blocked, 'task_conflict'):
                    ledger.lookup_edit(self.repo, changed)
                with self.assertRaisesRegex(Blocked, 'task_conflict'):
                    ledger.claim_edit(self.grant, self.repo, changed, PACKAGE, 'before')
        linked = resolve(link(self.repo.root, self.home / 'linked'), None)
        with self.assertRaisesRegex(Blocked, 'task_conflict'):
            ledger.lookup_edit(linked, self.job)

    def test_process_contention_and_recovery(self):
        linked = resolve(link(self.repo.root, self.home / 'linked'), None)
        parent, child = mp.Pipe()
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        process = mp.Process(target=reserve_until_exit,
                             args=(self.store.path, self.repo, self.grant, self.job, child))
        process.start()
        child.close()
        self.addCleanup(process.join, 12)
        self.assertTrue(parent.poll(10))
        owner = parent.recv()
        try:
            with self.assertRaises(Blocked) as error:
                with self.ledger.writer(self.repo):
                    self.fail('second writer entered')
            self.assertEqual(error.exception.code, 'writer_busy')
            with self.ledger.writer(linked):
                duplicate = self.ledger.claim_edit(self.grant, self.repo, self.job, PACKAGE, 'before')
                self.assertEqual((duplicate.id, duplicate.state, duplicate.owner), (owner.id, 'reserved', False))
            with self.store.transaction() as con:
                self.assertTrue(self.ledger.external_active(con, self.repo.key))
        finally:
            parent.send('exit')
            process.join(12)
        self.assertEqual(process.exitcode, 0)
        with self.ledger.writer(self.repo):
            duplicate = self.ledger.lookup_edit(self.repo, self.job)
            self.assertEqual((duplicate.id, duplicate.state, duplicate.owner), (owner.id, 'interrupted', False))
            self.assertFalse(self.ledger.advance(owner, 'reserved', 'submitted'))
        status = Service(self.store, Provider()).manage(self.host, 'status', self.fail)
        item, = status['recent']
        self.assertEqual((item['id'], item['kind'], item['state']), (owner.id, 'implement', 'interrupted'))
        self.assertTrue(item['possible_changes'])
        self.assertEqual(item['worktree_id'], self.repo.worktree_id)

    def test_no_native_recovery(self):
        claim = self.ledger.claim_edit(self.grant, self.repo, self.job, PACKAGE, 'before')
        self.assertFalse(self.ledger.advance(claim, 'reserved', 'native'))
        self.assertTrue(self.ledger.advance(claim, 'reserved', 'submitted'))
        self.assertFalse(self.ledger.advance(claim, 'submitted', 'native'))
        self.ledger.release(claim)
        old = self.ledger.lookup_edit(self.repo, self.job)
        self.assertEqual(old.state, 'interrupted')
        self.assertFalse(self.ledger.take_native(old))
        with self.store.transaction() as con:
            # 0.1.6 fallback SQL has no knowledge of the edit metadata.
            updated = con.execute("UPDATE receipts SET state='native', route='native', updated=1 "
                                  "WHERE id=? AND generation=? AND state=? AND token IS NULL",
                                  (old.id, old.generation, old.state))
            self.assertEqual(updated.rowcount, 0)
        self.assertFalse(self.ledger.finish(claim, ANSWER))

    def test_both_permissions_and_late_completion(self):
        read = self.store.status(self.repo.key, personal_destination())
        refused = self.ledger.claim_edit(read, self.repo, self.job, PACKAGE, 'before')
        self.assertEqual((refused.state, refused.owner), ('revoked', False))
        self.assertIsNone(self.ledger.lookup_edit(self.repo, self.job))
        for disable in (self.store.disable_implementation, self.store.disable):
            with self.subTest(disable=disable.__name__):
                job = replace(self.job, task_id=disable.__name__)
                owner = self.ledger.claim_edit(self.grant, self.repo, job, PACKAGE, 'before')
                self.assertTrue(self.ledger.advance(owner, 'reserved', 'submitted'))
                disable(self.repo.key)
                old_grant, self.grant = self.grant, self.enable()
                self.assertFalse(self.ledger.finish(owner, ANSWER))
                self.assertEqual(self.ledger.lookup_edit(self.repo, job).state, 'revoked')
                with self.store.transaction() as con:
                    self.assertTrue(self.ledger.external_active(con, self.repo.key))
                self.ledger.release(owner)
                with self.store.transaction() as con:
                    self.assertFalse(self.ledger.external_active(con, self.repo.key))
                refused = self.ledger.claim_edit(old_grant, self.repo, self.job, PACKAGE, 'before')
                self.assertEqual((refused.state, refused.owner), ('revoked', False))

    def test_revoked_owner_exit_preserves_only_released_disposition(self):
        for release, expected in ((True, 'revoked'), (False, 'interrupted')):
            with self.subTest(release=release):
                job = replace(self.job, task_id=expected)
                process = mp.Process(target=revoke_then_exit,
                                     args=(self.store.path, self.repo, self.grant, job, release))
                process.start()
                process.join(12)
                self.assertEqual(process.exitcode, 0)
                self.grant = self.enable()
                duplicate = self.ledger.lookup_edit(self.repo, job)
                status = Service(self.store, Provider()).manage(self.host, 'status', self.fail)
                item = next(row for row in status['recent'] if row['id'] == duplicate.id)
                self.assertEqual((duplicate.state, item['state']), (expected, expected))
                self.assertFalse(duplicate.owner)
                self.assertTrue(item['possible_changes'])

    def test_edit_cannot_use_read_only_reservation(self):
        read = self.store.status(self.repo.key, personal_destination())
        with self.assertRaisesRegex(Blocked, 'invalid_implementation'):
            self.ledger.claim(read, self.host, self.job, None)
        with self.assertRaisesRegex(Blocked, 'invalid_implementation'):
            self.ledger.claim(read, self.host, self.job, PACKAGE)

    def test_edit_without_package_never_reserves_native(self):
        with self.assertRaisesRegex(Blocked, 'invalid_implementation'):
            self.ledger.claim_edit(self.grant, self.repo, self.job, None, 'before')
        self.assertIsNone(self.ledger.lookup_edit(self.repo, self.job))

    def test_reserved_vault(self):
        self.store.disable(self.repo.key)
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.ledger.lookup_edit(self.repo, self.job)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.ledger.claim_edit(self.grant, self.repo, self.job, PACKAGE, 'before')
