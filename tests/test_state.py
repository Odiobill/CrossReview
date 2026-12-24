from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.provider import Destination, personal_destination
from crossreview.state import Store
from tests.fakes import cancel_while_reader_blocks


class StateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state" / "state.sqlite"
        self.key = "repo"
        self.dest = Destination("google", "account", "gemini-4-neon-high")
        self.other = Destination("google", "other", "gemini-4-neon-high")
        self.one = Store(self.path)
        self.two = Store(self.path)

    def test_permission_check_during_journal_removal_at_commit(self):
        grant = self.one.decide(self.one.begin(self.key, self.dest, "a", False), "accept")
        journal = Path(str(self.path) + "-journal")
        lstat = Path.lstat
        with self.one.transaction() as writer:
            writer.execute("INSERT INTO repositories VALUES ('other', 1, 1)")
            self.assertTrue(journal.exists())

            def commit_before_lookup(path):
                if path == journal:
                    writer.commit()
                return lstat(path)

            with patch.object(Path, "lstat", commit_before_lookup):
                self.assertTrue(self.two.current(grant))
            self.assertFalse(journal.exists())

    def test_unsafe_sidecars_block_permission_checks(self):
        target = self.path.with_name("target")
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            with self.subTest(suffix=suffix):
                sidecar.symlink_to(target)
                with self.assertRaisesRegex(Blocked, "state_unreadable"):
                    self.one.status(self.key, self.dest)
                sidecar.unlink()
                sidecar.touch()
                sidecar.chmod(0o644)
                with self.assertRaisesRegex(Blocked, "state_unreadable"):
                    self.one.status(self.key, self.dest)
                sidecar.chmod(0o600)
                target.hardlink_to(sidecar)
                with self.assertRaisesRegex(Blocked, "state_unreadable"):
                    self.one.status(self.key, self.dest)
                target.unlink()
                sidecar.unlink()

    def test_unreadable_sidecar_blocks_permission_checks(self):
        journal = Path(str(self.path) + "-journal")
        journal.touch(mode=0o600)
        lstat = Path.lstat

        def deny_lookup(path):
            if path == journal:
                raise PermissionError()
            return lstat(path)

        with patch.object(Path, "lstat", deny_lookup):
            with self.assertRaisesRegex(Blocked, "state_unreadable"):
                self.one.status(self.key, self.dest)

    def test_manual_enable_waits_for_disconnect(self):
        with self.one.transaction() as con:
            self.one.reserve_vault(con, self.key)
        with self.assertRaisesRegex(Blocked, "vault_reserved"):
            self.two.begin(self.key, self.dest, "manual", True)
        with self.two.transaction() as con:
            self.two.reserve_vault(con, None)
        self.assertIsNone(self.one.begin(self.key, self.dest, "a", False))
        self.assertIsNotNone(self.one.begin(self.key, self.dest, "a", True))

    def test_personal_profile_requires_accepted_policy_in_current_generation(self):
        store, key, dest = self.one, self.key, personal_destination()
        self.assertEqual(store.profile(key, dest)['state'], 'missing')
        form = store.begin(key, dest, 'a', False)
        self.assertEqual(store.profile(key, dest)['state'], 'awaiting')
        store.decide(form, 'decline')
        self.assertEqual(store.profile(key, dest)['state'], 'declined')
        enabled = store.decide(store.begin(key, dest, 'manual', True, implementation=True), 'accept')
        self.assertTrue(store.current(enabled))
        with store.transaction() as con:
            self.assertTrue(store.profile_in_transaction(con, key, dest)['editing_enabled'])
            # Simulate full disable and a narrower read grant from an older client.
            con.execute('INSERT INTO repositories VALUES (?, 1, 1)', (key,))
            con.execute("DELETE FROM decisions WHERE repo=? AND provider='antigravity/personal-v3'", (key,))
            con.execute("INSERT INTO decisions VALUES (?, 'antigravity/personal-v3', '', ?, "
                        "'enabled', NULL, NULL, NULL)", (key, dest.model))
        self.assertFalse(store.current(store.status(key, dest)))
        self.assertEqual(store.profile(key, dest)['state'], 'upgrade_required')
        store.disable(key)
        self.assertEqual(store.profile(key, dest)['state'], 'disabled')
        self.assertIsNone(store.begin(key, dest, 'again', False))
        with store.transaction() as con:
            store.reserve_vault(con, key)
        self.assertEqual(store.profile(key, dest), dict(policy='balanced-v1', state='disabled',
                         automatic_investigations=False, editing_enabled=False))
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            store.begin(key, dest, 'manual', True)

    def test_enrollment_wins_and_failed_switch(self):
        with self.one.transaction() as con:
            self.one.reserve_vault(con, 'old')
        challenge = self.two.begin(self.key, self.other, 'a', True)
        for decision in ('awaiting', 'enabled'):
            with self.assertRaises(Blocked):
                with self.one.transaction() as con:
                    self.one.reserve_vault(con, self.key)
            with self.two.transaction() as con:
                self.assertEqual(self.two.vault_key(con), 'old')
            if decision == 'awaiting':
                self.two.decide(challenge, 'accept')
        self.two.disable(self.key)
        with self.one.transaction() as con:
            self.one.reserve_vault(con, self.key)
        self.assertFalse(self.two.current(self.two.decide(challenge, 'accept')))
        self.assertEqual(self.two.status('old', self.dest).decision, 'disabled')

    def test_disable_wins(self):
        one, two, key, dest = self.one, self.two, self.key, self.dest
        pending = one.begin(key, dest, "r1", False)
        self.assertIsNone(two.begin(key, dest, "r1", False))
        self.assertIsNone(two.begin(key, dest, "r2", False))
        two.disable(key)
        self.assertFalse(one.current(one.decide(pending, "accept")))
        self.assertIsNone(one.begin(key, dest, "r2", False))
        replacement = two.begin(key, dest, "manual", True)
        enabled = two.decide(replacement, "accept")
        self.assertTrue(one.current(enabled))
        self.assertFalse(one.current(one.decide(pending, "accept")))
        self.assertIsNone(one.begin(key, self.other, "r3", False))
        two.disable(key)
        self.assertFalse(one.current(enabled))

    def test_cancel_while_reader_blocks_consent(self):
        form = self.one.begin(self.key, self.dest, "a", False)
        cancel = Event()
        grant = cancel_while_reader_blocks(self.path, cancel, self.one.decide, form, "accept", cancel)
        self.assertFalse(self.two.current(grant))
        self.assertEqual(self.two.status(self.key, self.dest).decision, "missing")
        self.assertIsNone(self.two.begin(self.key, self.dest, "a", False))

    def test_decline_and_cancel(self):
        one, key, dest = self.one, self.key, self.dest
        form = one.begin(key, dest, "a", False)
        one.decide(form, "cancel")
        self.assertIsNone(one.begin(key, dest, "a", False))
        form = one.begin(key, dest, "b", False)
        one.decide(form, "decline")
        self.assertIsNone(one.begin(key, dest, "c", False))
        self.assertTrue(one.current(one.decide(one.begin(key, dest, "manual", True), "accept")))

    def test_personal_upgrade_preserves_legacy_restrictions(self):
        personal = personal_destination()
        legacy = Destination(personal.provider, 'old', personal.model)
        form = self.one.begin(self.key, legacy, 'first', False)
        self.assertIsNone(self.two.begin(self.key, personal, 'second', False))
        self.one.decide(form, 'cancel')
        self.assertIsNone(self.two.begin(self.key, personal, 'first', False))
        self.assertIsNotNone(self.two.begin(self.key, personal, 'second', False))
        self.one.disable(self.key)
        self.assertIsNone(self.two.begin(self.key, personal, 'third', False))
        self.assertEqual(self.two.status(self.key, personal).decision, 'disabled')

    def test_narrow_personal_refusals_survive_upgrade(self):
        dest = personal_destination()
        with self.one.transaction() as con:
            con.execute("INSERT INTO cancelled VALUES (?, 'antigravity/personal-v1', '', ?, 'first')",
                        (self.key, dest.model))
            for repo, decision in (('declined', 'declined'), ('pending', 'awaiting')):
                con.execute("INSERT INTO decisions VALUES (?, 'antigravity/personal-v1', '', ?, "
                            "?, NULL, NULL, NULL)", (repo, dest.model, decision))
        self.assertIsNone(self.two.begin(self.key, dest, 'first', False))
        self.assertIsNotNone(self.two.begin(self.key, dest, 'second', False))
        for repo in ('declined', 'pending'):
            self.assertIsNone(self.two.begin(repo, dest, 'first', False))
        form = self.two.begin('declined', dest, 'manual', True)
        self.assertEqual(self.two.decide(form, 'cancel').decision, 'declined')

    def test_v2_restrictions_survive_fresh_consent_namespace(self):
        dest = personal_destination()
        with self.one.transaction() as con:
            con.execute("INSERT INTO cancelled VALUES (?, 'antigravity/personal-v2', '', ?, 'first')",
                        (self.key, dest.model))
            for decision in ('declined', 'awaiting'):
                con.execute("INSERT INTO decisions VALUES (?, 'antigravity/personal-v2', '', ?, "
                            "?, NULL, NULL, NULL)", (decision, dest.model, decision))
        self.assertIsNone(self.two.begin(self.key, dest, 'first', False))
        for decision in ('declined', 'awaiting'):
            self.assertIsNone(self.two.begin(decision, dest, 'first', False))

    def test_manual_recovers_abandoned_form(self):
        one, two, key, dest = self.one, self.two, self.key, self.dest
        abandoned = one.begin(key, dest, "a", False)
        replacement = two.begin(key, dest, "manual", True)
        self.assertFalse(one.current(one.decide(abandoned, "accept")))
        self.assertTrue(two.current(two.decide(replacement, "accept")))

    def test_unreadable_state(self):
        self.path.chmod(0o644)
        with self.assertRaises(Blocked):
            self.one.status(self.key, self.dest)
        self.path.chmod(0o600)
        self.path.unlink()
        with self.assertRaises(Blocked):
            self.one.status(self.key, self.dest)
