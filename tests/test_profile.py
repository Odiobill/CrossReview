"""Versioned personal consent with real 0.1.9 decision rows."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from crossreview.contracts import Host
from crossreview.provider import personal_destination, personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run


def seed_v3(store, key, *, editing=False):
    with store.transaction() as con:
        providers = ['antigravity/personal-v3']
        if editing:
            providers.append('implementation-v1/0/antigravity/personal-v3')
        for provider in providers:
            con.execute("INSERT INTO decisions VALUES (?, ?, '', 'gemini-4-neon-high', "
                        "'enabled', NULL, NULL, NULL)", (key, provider))


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        root = make_repo(self.home / 'repo')
        self.host = Host(root, 'first', 'main', False)
        repo = resolve(root, None)
        self.key = repo.key
        self.dest = personal_destination()
        (root / 'file.txt').write_text('updated')
        self.job = replace(case('ordinary'), base=repo.head, head=None,
                           target_mode='working', context_paths=())
        self.store = Store(self.home / 'private/state')
        self.provider = Provider()
        self.provider.status = personal_status()
        self.service = Service(self.store, self.provider)

    def test_investigation_cannot_enroll(self):
        store, key, dest, provider = self.store, self.key, self.dest, self.provider
        job = replace(self.job, kind='delegate', origin='controller')

        def refused(reason):
            with self.subTest(reason=reason):
                service = Service(Store(store.path), provider)
                out = service.execute(self.host, job, self.fail, Event())
                self.assertEqual((out.route, provider.prompt_count), ('none', 0))
                self.assertIn(reason, out.limitations)

        refused('missing')
        seed_v3(store, key, editing=True)
        refused('upgrade_required')
        pending = store.begin(key, dest, 'upgrade', False)
        refused('awaiting')
        store.decide(pending, 'decline')
        refused('declined')
        self.service.manage(self.host, 'enable', Decisions('accept'))
        old = store.status(key, dest)
        store.disable(key)
        refused('disabled')
        self.service.manage(self.host, 'enable', Decisions('accept'))
        with patch.object(Store, 'status', return_value=old):
            refused('authorization_withdrawn')
        store.disable(key)
        with store.transaction() as con:
            store.reserve_vault(con, key)
        refused('vault_reserved')

    def test_account_specific_permission_does_not_allow_investigations(self):
        provider = Provider()
        service = Service(self.store, provider)
        service.manage(self.host, 'enable', Decisions('accept'))
        job = replace(self.job, kind='delegate', origin='controller')
        out = service.execute(self.host, job, self.fail, Event())
        self.assertEqual((out.route, provider.prompt_count), ('none', 0))

    def test_upgrade_requires_consent(self):
        store, key, dest, provider = self.store, self.key, self.dest, self.provider
        seed_v3(store, key, editing=True)
        old_edit = store.edit_status(key, dest)
        self.assertEqual(old_edit.decision, 'enabled')
        self.assertFalse(store.current(old_edit))
        self.assertFalse(store.current(store.status(key, dest)))
        profile = store.profile(key, dest)
        self.assertEqual(profile['state'], 'upgrade_required')
        self.assertFalse(profile['automatic_investigations'])
        self.assertFalse(profile['editing_enabled'])
        ask = Decisions('cancel')
        result = self.service.execute(self.host, self.job, ask, Event())
        self.assertEqual(result.state, 'pending')
        self.assertEqual(len(ask.forms), 1)
        self.assertEqual(provider.prompt_count, 0)
        self.assertEqual(store.profile(key, dest), profile)
        self.assertEqual(store.decisions(key, dest), ('enabled', 'enabled'))
        self.assertIsNone(store.begin(key, dest, ask.forms[0].assignment, False))
        self.service.manage(self.host, 'enable', Decisions('accept'))
        self.assertEqual(store.decisions(key, dest), ('enabled', 'enabled'))
        self.assertEqual(store.profile(key, dest), dict(policy='balanced-v1', state='active',
                         automatic_investigations=True, editing_enabled=True))
        self.assertTrue(store.current(old_edit))

    def test_review_upgrade_never_adds_editing(self):
        store, key, dest = self.store, self.key, self.dest
        seed_v3(store, key)
        form = store.begin(key, dest, 'first', False)
        self.assertEqual(store.profile(key, dest)['state'], 'awaiting')
        self.assertFalse(store.current(store.decide(form, 'decline')))
        self.assertEqual(store.profile(key, dest)['state'], 'declined')
        self.assertEqual(store.decisions(key, dest), ('enabled', 'missing'))
        self.assertIsNone(store.begin(key, dest, 'second', False))
        self.assertEqual(store.begin(key, dest, 'third', False, implementation=True).decision, 'declined')
        store.decide(store.begin(key, dest, 'manual', True), 'cancel')
        self.assertEqual(store.profile(key, dest)['state'], 'declined')
        self.assertTrue(store.current(store.decide(store.begin(key, dest, 'manual', True), 'accept')))
        self.assertEqual(store.decisions(key, dest), ('enabled', 'missing'))
        self.assertFalse(store.profile(key, dest)['editing_enabled'])

    def test_combined_upgrade_decline_only_suppresses_editing(self):
        store, key, dest = self.store, self.key, self.dest
        seed_v3(store, key)
        form = store.begin(key, dest, 'edit', False, implementation=True)
        store.decide(form, 'decline')
        self.assertEqual(store.decisions(key, dest), ('enabled', 'declined'))
        self.assertEqual(store.profile(key, dest)['state'], 'upgrade_required')
        self.assertTrue(store.current(store.decide(store.begin(key, dest, 'read', False), 'accept')))
        self.assertFalse(store.profile(key, dest)['editing_enabled'])
        self.assertEqual(store.begin(key, dest, 'edit2', False, implementation=True).decision, 'declined')
        grant = store.decide(store.begin(key, dest, 'manual', True, implementation=True), 'accept')
        self.assertTrue(store.current(grant))
        self.assertTrue(store.profile(key, dest)['editing_enabled'])

    def test_upgrade_late_reply(self):
        store, key, dest = self.store, self.key, self.dest
        seed_v3(store, key, editing=True)
        other = Store(store.path)
        old = store.edit_status(key, dest)
        pending = store.begin(key, dest, 'first', False)
        # A 0.1.9 client disables and another reenables editing without
        # understanding the pending policy upgrade.
        with other.transaction() as con:
            con.execute('INSERT INTO edit_generations VALUES (?, 1)', (key,))
            con.execute("DELETE FROM decisions WHERE repo=? AND provider LIKE 'implementation-v1/%'", (key,))
        with other.transaction() as con:
            con.execute("INSERT INTO decisions VALUES (?, 'implementation-v1/0/antigravity/personal-v3', "
                        "'', ?, 'enabled', NULL, NULL, NULL)", (key, dest.model))
        stale = store.decide(pending, 'accept')
        self.assertFalse(store.current(stale))
        self.assertFalse(store.current(old))
        self.assertEqual(store.profile(key, dest)['state'], 'upgrade_required')
        replacement = other.begin(key, dest, 'manual', True, implementation=True)
        self.assertTrue(other.current(other.decide(replacement, 'accept')))
        self.assertFalse(store.current(store.decide(pending, 'accept')))
        self.assertFalse(store.current(old))

    def test_pre_upgrade_cancellation_stays_assignment_specific(self):
        store, key, dest = self.store, self.key, self.dest
        seed_v3(store, key, editing=True)
        with store.transaction() as con:
            con.execute("INSERT INTO cancelled VALUES (?, 'antigravity/personal-v3', '', ?, 'read')",
                        (key, dest.model))
            con.execute("INSERT INTO cancelled VALUES (?, 'implementation-v1/0/antigravity/personal-v3', "
                        "'', ?, 'edit')", (key, dest.model))
        self.assertIsNone(store.begin(key, dest, 'read', False))
        self.assertEqual(store.begin(key, dest, 'edit', False, implementation=True).decision, 'cancelled')
        self.assertIsNotNone(store.begin(key, dest, 'new', False))

    def test_unknown_policy_decision_is_not_consent(self):
        store, key, dest = self.store, self.key, self.dest
        grant = store.decide(store.begin(key, dest, 'first', False), 'accept')
        with store.transaction() as con:
            con.execute("UPDATE decisions SET decision='active' WHERE repo=? AND provider!='antigravity/personal-v3'",
                        (key,))
        self.assertFalse(store.current(grant))
        self.assertFalse(store.profile(key, dest)['automatic_investigations'])

    def test_undisclosed_editing_cannot_be_activated_by_upgrade(self):
        store, key, dest = self.store, self.key, self.dest
        seed_v3(store, key)
        pending = store.begin(key, dest, 'first', False)
        with store.transaction() as con:
            con.execute("INSERT INTO decisions VALUES (?, 'implementation-v1/0/antigravity/personal-v3', "
                        "'', ?, 'enabled', NULL, NULL, NULL)", (key, dest.model))
        self.assertEqual(store.decide(pending, 'accept').decision, 'stale')
        self.assertFalse(store.profile(key, dest)['editing_enabled'])

    def test_profile_discovery(self):
        root = self.host.primary
        linked, clone = link(root, self.home / 'linked'), self.home / 'clone'
        run(root, 'clone', '-q', '--local', '.', str(clone))
        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
        self.provider.status = replace(personal_status(('missing_runtime',)), account_key='changed')
        restarted = Service(Store(self.store.path), self.provider)
        ask = Decisions()
        for action in ('status', 'doctor'):
            for path, state in ((root, 'active'), (linked, 'active'), (clone, 'missing')):
                status = restarted.manage(replace(self.host, primary=path), action, ask)
                self.assertEqual(status['profile'], dict(policy='balanced-v1', state=state,
                                 automatic_investigations=path != clone, editing_enabled=path != clone))
                self.assertEqual(status['readiness']['state'], 'blocked')
                self.assertEqual(status['quota']['state'], 'not_checked')
        for dest in (replace(self.dest, model='other'), replace(self.dest, provider='other')):
            self.assertEqual(restarted.store.profile(self.key, dest)['state'], 'missing')
        self.assertFalse(ask.forms)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_only_user_requests_offer_upgrade(self):
        seed_v3(self.store, self.key)
        ask = Decisions('accept')
        for gate, external, state in (('one', False, 'fallback'), ('two', True, 'unavailable')):
            job = replace(self.job, origin='workflow', run='run', gate=gate, round=0, external_only=external)
            result = self.service.execute(self.host, job, ask, Event())
            self.assertEqual(result.state, state)
            self.assertIn('upgrade_required', result.limitations)
            self.assertFalse(ask.forms)
        self.assertEqual(self.provider.prompt_count, 0)
        self.assertEqual(self.service.execute(self.host, self.job, ask, Event()).state, 'complete')
        self.assertEqual(len(ask.forms), 1)
        self.assertEqual(self.provider.prompt_count, 1)

    def test_declined_upgrade_and_disabled_repository_do_not_prompt(self):
        seed_v3(self.store, self.key, editing=True)
        self.service.manage(self.host, 'enable', Decisions('decline'))
        for reason in ('declined', 'disabled'):
            host = replace(self.host, request_id=reason)
            result = self.service.execute(host, self.job, self.fail, Event())
            self.assertEqual(result.state, 'fallback')
            self.assertIn(reason, result.limitations)
            self.assertEqual(self.provider.prompt_count, 0)
            self.store.disable(self.key)
