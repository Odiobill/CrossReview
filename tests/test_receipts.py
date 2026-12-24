from dataclasses import replace
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import unittest

from crossreview.contracts import Assignment, Host, Outcome
from crossreview.provider import Destination
from crossreview.screen import Package
from crossreview.state import Store
from crossreview.receipts import Ledger

JOB = Assignment('ordinary', 'private purpose', 'user', None, 'working', None,
                 None, (), ('private rubric',), (), (), 'review')
PACKAGE = Package(b'private source', {'a.py': b'private source'}, 'digest')
HOST = Host(Path('/repo'), 'request', 'main', False)
DEST = Destination('antigravity', 'account', 'gemini-4-neon-high')


def reserve(path, grant, barrier, claims, submitted):
    ledger = Ledger(Store(path))
    barrier.wait()
    claim = ledger.claim(grant, HOST, JOB, PACKAGE)
    if claim.owner and submitted:
        ledger.advance(claim, 'reserved', 'submitted')
    claims.put(claim)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'state' / 'db'
        self.store = Store(self.path)
        self.grant = self.store.decide(self.store.begin('repo', DEST, 'a', True), 'accept')
        self.ledger = Ledger(self.store)

    def test_external_active(self):
        claim = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, 'repo'))
            self.assertIsNone(con.row_factory)
        self.store.disable('repo')
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, 'repo'))
        self.assertTrue(self.ledger.advance(claim, 'reserved', 'native'))
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, 'repo'))

    def test_live_submitted_and_native_only_receipts(self):
        native = self.ledger.claim(self.grant, HOST, JOB, None)
        self.assertTrue(native.owner)
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, 'repo'))
        external = self.ledger.claim(self.grant, replace(HOST, request_id='external'), JOB, PACKAGE)
        self.assertTrue(self.ledger.advance(external, 'reserved', 'submitted'))
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, 'repo'))
            self.assertFalse(self.ledger.external_active(con, 'unrelated'))
        self.assertTrue(self.ledger.finish(external, Outcome('complete', 'external', 'approve', (), (), external.id)))
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, 'repo'))

    def test_revoked_release_and_dead_owner(self):
        claim = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        self.store.disable('repo')
        with self.store.transaction() as con:
            self.assertTrue(self.ledger.external_active(con, 'repo'))
        self.ledger.release(claim)
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, 'repo'))
        self.assertFalse(self.ledger.advance(claim, 'reserved', 'native'))
        renewed = self.store.decide(self.store.begin('repo', DEST, 'b', True), 'accept')
        pid = os.fork()
        if pid == 0:
            Ledger(Store(self.path)).claim(renewed, replace(HOST, request_id='dead'), JOB, PACKAGE)
            os._exit(0)
        os.waitpid(pid, 0)
        with self.store.transaction() as con:
            self.assertFalse(self.ledger.external_active(con, 'repo'))

    def test_concurrent_claim_and_late_answer(self):
        barrier, claims = mp.Barrier(2), mp.Queue()
        processes = [mp.Process(target=reserve, args=(self.path, self.grant, barrier, claims, False))
                     for _ in range(2)]
        for process in processes:
            process.start()
        results = [claims.get(timeout=5) for process in processes]
        for process in processes:
            process.join(5)
        self.assertEqual(sum(c.owner for c in results), 1)
        claim = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        self.assertEqual(claim.state, 'interrupted')
        self.assertFalse(claim.owner)
        self.assertTrue(self.ledger.take_native(claim))
        self.assertFalse(self.ledger.take_native(claim))
        winner = next(c for c in results if c.owner)
        self.assertFalse(self.ledger.finish(winner, Outcome('complete', 'external', 'approve', (), (), winner.id)))

    def test_late_answer_after_fallback(self):
        winner = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        self.assertTrue(self.ledger.advance(winner, 'reserved', 'submitted'))
        self.assertTrue(self.ledger.advance(winner, 'submitted', 'native'))
        self.assertFalse(self.ledger.finish(winner, Outcome('complete', 'external', 'approve', (), (), winner.id)))
        self.assertFalse(self.ledger.claim(self.grant, HOST, JOB, PACKAGE).owner)

    def test_interrupted_submission_and_changed_inputs(self):
        for submitted in (False, True):
            with self.subTest(submitted=submitted):
                host = Host(Path('/repo'), str(submitted), 'main', False)
                pid = os.fork()
                if pid == 0:
                    ledger = Ledger(Store(self.path))
                    claim = ledger.claim(self.grant, host, JOB, PACKAGE)
                    if submitted:
                        ledger.advance(claim, 'reserved', 'submitted')
                    os._exit(0)
                os.waitpid(pid, 0)
                changed = Package(b'changed report', {}, 'changed')
                self.assertEqual(self.ledger.claim(self.grant, host, JOB, changed).state, 'pending')
                claim = self.ledger.claim(self.grant, host, JOB, PACKAGE)
                self.assertEqual(claim.state, 'interrupted')
                self.assertTrue(self.ledger.take_native(claim))
        self.store.disable('repo')
        renewed = self.store.decide(self.store.begin('repo', DEST, 'b', True), 'accept')
        self.assertFalse(self.ledger.claim(renewed, host, JOB, PACKAGE).owner)
        new = Host(Path('/repo'), 'new-request', 'main', False)
        self.assertTrue(self.ledger.claim(renewed, new, JOB, PACKAGE).owner)

    def test_ambiguous_restart_and_no_raw_material(self):
        host = Host(Path('/repo'), None, 'main', False)
        winner = self.ledger.claim(self.grant, host, JOB, PACKAGE)
        self.assertTrue(winner.owner)
        self.assertTrue(self.ledger.advance(winner, 'reserved', 'submitted'))
        from crossreview.contracts import Finding
        answer = Outcome('complete', 'external', 'approve',
                         (Finding('test', 'low', 'private answer', 'private evidence'),), (), winner.id)
        self.assertTrue(self.ledger.finish(winner, answer))
        self.assertFalse(Ledger(Store(self.path)).claim(self.grant, host, JOB, PACKAGE).owner)
        raw = self.path.read_bytes()
        for value in (b'private purpose', b'private rubric', b'private source', b'private answer', b'private evidence'):
            self.assertNotIn(value, raw)

    def test_switching_delegation_origin_does_not_repeat_a_request(self):
        for origin, other in (('user', 'controller'), ('controller', 'user')):
            with self.subTest(first=origin):
                first = replace(JOB, kind='delegate', origin=origin, context_paths=(origin + '.py',))
                repeat = replace(first, origin=other)
                host = replace(HOST, request_id=origin)
                claim = self.ledger.claim(self.grant, host, first, PACKAGE)
                self.assertTrue(claim.owner)
                for request in (host, replace(host, request_id=None)):
                    duplicate = self.ledger.claim(self.grant, request, repeat, PACKAGE, fingerprint='changed')
                    self.assertEqual((duplicate.owner, duplicate.id, duplicate.state), (False, claim.id, 'pending'))

    def test_anonymous_investigation_blocks_matching_user_delegation_only(self):
        job = replace(JOB, kind='delegate', origin='controller')
        first = self.ledger.claim(self.grant, replace(HOST, request_id=None), job, PACKAGE)
        repeat = self.ledger.claim(self.grant, HOST, replace(job, origin='user'), PACKAGE)
        self.assertEqual((repeat.owner, repeat.id), (False, first.id))
        self.assertTrue(self.ledger.claim(self.grant, HOST, JOB, PACKAGE).owner)

    def test_anonymous_reordered_paths_cannot_resubmit(self):
        host = replace(HOST, request_id=None)
        paths = ('a.py', 'b.py')
        job = replace(JOB, context_paths=paths, artifact_paths=paths, untracked_paths=paths)
        first = self.ledger.claim(self.grant, host, job, PACKAGE, fingerprint='original')
        self.assertTrue(self.ledger.advance(first, 'reserved', 'submitted'))
        for field in ('context_paths', 'artifact_paths', 'untracked_paths'):
            with self.subTest(field=field):
                reordered = replace(job, **{field: paths[::-1]})
                claim = self.ledger.claim(self.grant, host, reordered, PACKAGE, fingerprint='changed')
                self.assertEqual((claim.owner, claim.id, claim.state), (False, first.id, 'pending'))
        self.assertEqual(len(self.ledger.recent('repo')), 1)

    def test_inactive_native_takeover_survives_disable(self):
        winner = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        self.assertTrue(self.ledger.advance(winner, 'reserved', 'interrupted'))
        claim = self.ledger.claim(self.grant, HOST, JOB, PACKAGE)
        self.store.disable('repo')
        self.assertTrue(self.ledger.take_native(claim))
        self.assertFalse(self.ledger.take_native(claim))
