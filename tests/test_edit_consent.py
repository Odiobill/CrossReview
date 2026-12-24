"""Offline repository consent for writable delegation."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from crossreview.contracts import Blocked, Host
from crossreview.provider import personal_destination, personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run
from tests.test_profile import seed_v3


class EditConsentTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.host = Host(make_repo(self.home / 'repo'), 'first', 'main', False)
        self.repo = resolve(self.host.primary, None)
        self.dest = personal_destination()
        self.store = Store(self.home / 'private/state')
        self.provider = Provider()
        self.provider.status = personal_status()
        self.service = Service(self.store, self.provider)

    def edit(self, ask, task='first', **kwargs):
        return self.service._authorize_edit(self.host, self.repo, self.dest, task, ask, Event(), **kwargs)

    def test_combined_and_upgrade(self):
        ask = Decisions('accept')
        data = self.service.manage(self.host, 'enable_implementation', ask)
        self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'enabled'))
        self.assertEqual(len(ask.forms), 1)
        self.assertEqual(set(ask.forms[0].scopes), {'review', 'investigation', 'implementation'})
        self.assertTrue(self.store.current(self.edit(self.fail)))

        self.service.manage(self.host, 'disable', self.fail)
        self.host = replace(self.host, role=None)
        data = self.service.manage(self.host, 'enable', Decisions('accept'))
        self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'disabled'))
        ask = Decisions('accept')
        self.assertTrue(self.store.current(self.edit(ask, manual=True)))
        self.assertEqual([form.scopes for form in ask.forms], [('implementation',)])

    def test_scope_and_passive_diagnostics(self):
        linked = link(self.host.primary, self.home / 'linked')
        self.repo = resolve(linked, None)
        ask = Decisions('accept')
        self.assertTrue(self.store.current(self.edit(ask)))
        self.assertEqual((ask.forms[0].project, ask.forms[0].target), (str(self.host.primary), str(linked)))
        self.assertEqual(self.store.edit_status(self.repo.key, replace(self.dest, model='other')).decision,
                         'missing')
        clone = self.home / 'clone'
        run(self.host.primary, 'clone', '-q', '--local', '.', str(clone))
        self.provider.status = personal_status(('missing_runtime',))
        restarted = Service(Store(self.store.path), self.provider)
        for action in ('status', 'doctor'):
            for root, expected in ((linked, 'enabled'), (self.host.primary, 'enabled'), (clone, 'missing')):
                data = restarted.manage(replace(self.host, primary=root), action, self.fail)
                self.assertEqual((data['grant'], data['implementation_grant']), (expected, expected))
                self.assertEqual(data['readiness']['state'], 'blocked')
                self.assertEqual(data['quota']['state'], 'not_checked')

    def test_status_reads_both_grants_before_concurrent_disable(self):
        self.edit(Decisions('accept'))
        other = Store(self.store.path)
        transaction = self.store.transaction

        @contextmanager
        def disable_after_read():
            self.store.transaction = transaction
            with transaction() as con:
                yield con
            other.disable(self.repo.key)

        self.store.transaction = disable_after_read
        data = self.service.manage(self.host, 'status', self.fail)
        self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'enabled'))
        self.assertTrue(data['profile']['editing_enabled'])
        self.assertEqual(other.status(self.repo.key, self.dest).decision, 'disabled')

    def test_legacy_edit_requires_balanced_before_reuse(self):
        seed_v3(self.store, self.repo.key, editing=True)
        ask = Decisions('decline')
        self.assertEqual(self.edit(ask).decision, 'declined')
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('enabled', 'enabled'))
        self.assertEqual(self.edit(self.fail, 'second').decision, 'declined')
        self.assertTrue(self.store.current(self.edit(Decisions('accept'), manual=True)))

    def test_edit_disable_during_retained_upgrade(self):
        seed_v3(self.store, self.repo.key, editing=True)
        other = Store(self.store.path)

        def disable(form):
            other.disable_implementation(self.repo.key)
            self.assertEqual(other.profile(self.repo.key, self.dest)['state'], 'upgrade_required')
            return 'accept'

        self.assertEqual(self.edit(disable).decision, 'stale')
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('enabled', 'disabled'))
        self.assertFalse(self.store.current(self.store.status(self.repo.key, self.dest)))

    def test_revoke_and_reenable(self):
        store = self.store
        old_edit = self.edit(Decisions('accept'))
        read = store.status(self.repo.key, self.dest)
        linked = link(self.host.primary, self.home / 'linked')
        offline = Service(Store(store.path), self.provider)
        offline.inspect = lambda: self.fail('unexpected discovery')
        data = offline.manage(replace(self.host, primary=linked), 'disable_implementation', self.fail)
        self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'disabled'))
        self.assertTrue(store.current(read))
        self.assertFalse(store.current(old_edit))
        self.assertEqual(self.edit(self.fail).decision, 'disabled')
        new_edit = self.edit(Decisions('accept'), manual=True)
        self.assertFalse(store.current(old_edit))
        with store.transaction() as con:
            self.assertFalse(store.current_in_transaction(con, old_edit))
            self.assertTrue(store.current_in_transaction(con, new_edit))
            self.assertTrue(store.current_in_transaction(con, read))
            # The 0.1.6 process knows only these tables.
            con.execute('INSERT INTO repositories VALUES (?, 1, 1) '
                        'ON CONFLICT(repo) DO UPDATE SET generation=generation+1, disabled=1',
                        (self.repo.key,))
            con.execute('DELETE FROM decisions WHERE repo=?', (self.repo.key,))
            con.execute('DELETE FROM cancelled WHERE repo=?', (self.repo.key,))
        data = self.service.manage(self.host, 'enable', Decisions('accept'))
        self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'disabled'))
        self.assertFalse(store.current(new_edit))
        self.assertFalse(store.current(read))
        self.assertEqual(self.edit(self.fail).decision, 'disabled')
        self.assertTrue(store.current(self.edit(Decisions('accept'), manual=True)))
        self.assertFalse(store.current(new_edit))
        data = offline.manage(self.host, 'disable', self.fail)
        self.assertEqual((data['grant'], data['implementation_grant']), ('disabled', 'disabled'))

    def test_edit_requires_current_read(self):
        grant = self.edit(Decisions('accept'))
        with self.store.transaction() as con:
            con.execute("DELETE FROM decisions WHERE provider='antigravity/personal-v3'")
            self.assertFalse(self.store.current_in_transaction(con, grant))
        self.assertFalse(self.store.current(grant))

    def test_restricted_enrollment(self):
        for host in (replace(self.host, role='child'), replace(self.host, role='invalid'),
                     replace(self.host, local_only=True)):
            with self.assertRaisesRegex(Blocked, 'restricted_controller'):
                self.service.manage(host, 'enable_implementation', self.fail)
            with self.assertRaisesRegex(Blocked, 'restricted_controller'):
                self.service._authorize_edit(host, self.repo, self.dest, 'task', self.fail, Event())
        self.provider.status = Provider().status
        with self.assertRaises(Blocked):
            self.service.manage(self.host, 'enable_implementation', self.fail)
        self.provider.status = personal_status()
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.service.manage(self.host, 'enable_implementation', self.fail)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.edit(self.fail)

    def test_declines_preserve_read_and_require_manual_recovery(self):
        self.assertEqual(self.edit(Decisions('decline')).decision, 'declined')
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'missing')
        self.assertEqual(self.edit(self.fail, 'second').decision, 'declined')
        self.service.manage(self.host, 'enable', Decisions('decline'))
        self.edit(Decisions('cancel'), manual=True)
        self.edit(Decisions('decline'), manual=True)
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'declined')
        self.service.manage(self.host, 'enable', Decisions('accept'))
        self.edit(Decisions('decline'), manual=True)
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'enabled')
        self.assertEqual(self.edit(self.fail, 'third').decision, 'declined')
        self.assertTrue(self.store.current(self.edit(Decisions('accept'), manual=True)))

    def test_cancelled_and_unavailable_suppress_only_same_assignment(self):
        for answer in ('cancel', 'form_unavailable'):
            ask = Decisions(answer)
            self.assertFalse(self.store.current(self.edit(ask, answer)))
            repeat = self.edit(self.fail, answer)
            self.assertFalse(self.store.current(repeat))
            self.assertEqual(repeat.decision, 'cancelled')
            self.assertEqual(len(ask.forms), 1)
            self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'missing')
        self.service.manage(self.host, 'enable', Decisions('accept'))
        self.assertFalse(self.store.current(self.edit(Decisions('cancel'), 'next')))
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'enabled')
        self.assertTrue(self.store.current(self.edit(Decisions('accept'), 'final')))

    def test_shared_pending_and_manual_recovery(self):
        other = Store(self.store.path)

        def replace_with_read(form):
            self.assertEqual(self.edit(self.fail, 'other').decision, 'awaiting')
            self.assertIsNone(other.begin(self.repo.key, self.dest, 'other', False))
            with self.assertRaisesRegex(Blocked, 'vault_external_active'):
                with other.transaction() as con:
                    other.reserve_vault(con, self.repo.key)
            replacement = other.begin(self.repo.key, self.dest, 'manual', True)
            self.assertTrue(other.current(other.decide(replacement, 'accept')))
            return 'accept'

        self.assertEqual(self.edit(replace_with_read).decision, 'stale')
        self.assertEqual(other.edit_status(self.repo.key, self.dest).decision, 'missing')

        def replace_upgrade(form):
            self.assertEqual(self.edit(self.fail, 'other').decision, 'awaiting')
            self.assertTrue(other.current(self.edit(Decisions('accept'), manual=True)))
            return 'decline'

        self.assertEqual(self.edit(replace_upgrade).decision, 'stale')
        self.assertTrue(other.current(self.edit(self.fail)))

    def test_pending_read_and_legacy_restrictions(self):
        for dest in (self.dest, replace(self.dest, account_key='legacy')):
            pending = self.store.begin(self.repo.key, dest, 'first', False)
            waiting = self.edit(self.fail)
            self.assertFalse(self.store.current(waiting))
            self.assertEqual(waiting.decision, 'awaiting')
            self.store.decide(pending, 'cancel')
            cancelled = self.edit(self.fail)
            self.assertFalse(self.store.current(cancelled))
            self.assertEqual(cancelled.decision, 'cancelled')
        legacy = replace(self.dest, account_key='legacy')
        self.store.decide(self.store.begin(self.repo.key, legacy, 'second', False), 'decline')
        self.assertFalse(self.store.current(self.edit(self.fail, 'second')))
        self.assertTrue(self.store.current(self.edit(Decisions('accept'), manual=True)))
        self.assertEqual(self.store.status(self.repo.key, legacy).decision, 'declined')

    def test_disable_invalidates_pending_forms(self):
        for action in ('disable_implementation', 'disable'):
            def revoke(form):
                self.service.manage(self.host, action, self.fail)
                return 'accept'

            self.assertEqual(self.edit(revoke, manual=True).decision, 'stale')
            self.assertEqual(self.store.status(self.repo.key, self.dest).decision,
                             'missing' if action == 'disable_implementation' else 'disabled')
            self.assertEqual(self.edit(self.fail).decision, 'disabled')

    def test_stale_workspace_destination_and_cancel(self):
        cancel = Event()

        def stop(form):
            cancel.set()
            return 'accept'

        result = self.service._authorize_edit(self.host, self.repo, self.dest, 'a', stop, cancel)
        self.assertFalse(self.store.current(result))

        def change_destination(form):
            self.provider.status = Provider().status
            return 'accept'

        self.assertFalse(self.store.current(self.edit(change_destination, 'b')))
        self.provider.status = personal_status()

        def change_workspace(form):
            run(self.host.primary, 'commit', '-q', '--allow-empty', '-m', 'move HEAD')
            return 'accept'

        self.assertFalse(self.store.current(self.edit(change_workspace, 'c')))
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'missing')

    def test_late_legacy_refusal_invalidates_combined_form(self):
        def answer(form):
            legacy = replace(self.dest, account_key='legacy')
            other = Store(self.store.path)
            pending = other.begin(self.repo.key, legacy, 'older-client', False)
            other.decide(pending, 'decline')
            return 'accept'

        self.assertEqual(self.edit(answer).decision, 'stale')
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'declined')
        self.assertEqual(self.store.edit_status(self.repo.key, self.dest).decision, 'missing')

    def test_scope_and_destination_bound_to_token(self):
        pending = self.store.begin(self.repo.key, self.dest, 'task', True, implementation=True)
        for changed in (replace(pending, scopes=('implementation',)),
                        replace(pending, dest=replace(self.dest, model='other')),
                        replace(pending, assignment='other')):
            self.assertEqual(self.store.decide(changed, 'accept').decision, 'stale')
        self.assertTrue(self.store.current(self.store.decide(pending, 'accept')))

    def test_edit_decline_survives_loss_of_runtime(self):
        def answer(choice):
            def respond(form):
                self.provider.status = personal_status(('missing_runtime',))
                return choice
            return respond

        with self.assertRaisesRegex(Blocked, 'provider_not_ready'):
            self.edit(answer('accept'))
        self.provider.status = personal_status()
        self.assertEqual(self.edit(answer('decline'), 'second').decision, 'declined')
        self.provider.status = personal_status()
        self.assertEqual(self.edit(self.fail, 'third').decision, 'declined')
        self.assertEqual(self.store.status(self.repo.key, self.dest).decision, 'missing')
