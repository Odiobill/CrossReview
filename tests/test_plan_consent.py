"""Atomic named plan consent with synthetic repositories and a simulated provider."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked, Host
from crossreview.plans import PlanTerms
from crossreview.provider import personal_destination, personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.fakes import Decisions, Provider, cancel_while_reader_blocks
from tests.repos import link, make_repo, run
from tests.test_profile import seed_v3


class PlanConsentTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.host = Host(make_repo(self.home / 'repo'), 'host-request', 'main', False)
        self.repo = resolve(self.host.primary, None)
        self.dest = personal_destination()
        self.store = Store(self.home / 'private/state')
        self.provider = Provider()
        self.provider.status = personal_status()
        self.service = Service(self.store, self.provider)
        self.terms = PlanTerms('Checkout', 'Shipping only, exclude billing', 'Shipping tests pass')
        self.cancel = Event()

    def authorize(self, ask, request='first', *, service=None, terms=None, host=None, worktree=None):
        return (service or self.service).authorize_plan(host or self.host, terms or self.terms, request,
                                                       worktree, ask, self.cancel)

    def test_atomic_authorization(self):
        store, repo, dest = self.store, self.repo, self.dest
        before = store.decisions(repo.key, dest)
        for choice in ('decline', 'form_unavailable', 'timeout', 'cancel', 'cancelled', 'stale'):
            with self.subTest(choice=choice):
                ask = Decisions('accept' if choice in ('cancelled', 'stale') else choice)

                def respond(form):
                    if choice == 'cancelled':
                        self.cancel.set()
                    if choice == 'stale':
                        run(repo.root, 'commit', '-qm', 'change', '--allow-empty')
                    return ask(form)

                result = self.authorize(respond, choice)
                self.cancel.clear()
                self.assertNotIn('plan_id', result)
                self.assertEqual(len(ask.forms), 1)
                self.assertEqual(store.decisions(repo.key, dest), before)
                other = Service(Store(store.path), self.provider)
                self.assertNotIn('plan_id', self.authorize(self.fail, choice, service=other))
        independent = replace(self.terms, name='Catalog')
        other_id = self.authorize(Decisions('accept'), 'independent', terms=independent)['plan_id']
        ask = Decisions('accept')
        plan_id = self.authorize(ask, 'explicit-again')['plan_id']
        self.assertNotEqual(other_id, plan_id)
        self.assertEqual(len(ask.forms), 1)
        self.assertEqual(ask.forms[0].scopes, ())
        self.assertEqual(store.decisions(repo.key, dest), ('enabled', 'enabled'))
        self.assertNotIn('plan_id', self.authorize(self.fail, 'decline'))

    def test_fresh_identical_and_conflicting(self):
        ask = Decisions('accept')
        plan_id = self.authorize(ask)['plan_id']
        self.assertRegex(plan_id, r'^pl_[0-9a-f]{32}$')
        self.assertEqual([form.scopes for form in ask.forms], [('review', 'investigation', 'implementation')])
        self.assertTrue(self.store.profile(self.repo.key, self.dest)['editing_enabled'])
        run(self.repo.root, 'commit', '-qm', 'next', '--allow-empty')
        self.assertEqual(self.authorize(self.fail)['plan_id'], plan_id)
        self.assertEqual(self.authorize(self.fail, 'repeat')['plan_id'], plan_id)
        for terms in (replace(self.terms, scope='expanded'), replace(self.terms, name='  CHECKOUT '),
                      replace(self.terms, completion='never'), replace(self.terms, document='file.txt')):
            with self.subTest(terms=terms), self.assertRaises(Blocked):
                self.authorize(self.fail, 'changed', terms=terms)
        with self.assertRaises(Blocked):
            self.authorize(self.fail, terms=replace(self.terms, name='Other'))
        linked = resolve(link(self.repo.root, self.home / 'next'), None)
        with self.assertRaises(Blocked):
            self.authorize(self.fail, 'retarget', worktree=linked.worktree_id)

    def test_review_only(self):
        self.service.manage(self.host, 'enable', Decisions('accept'))
        ask = Decisions('accept')
        self.assertIn('plan_id', self.authorize(ask))
        self.assertEqual([form.scopes for form in ask.forms], [('implementation',)])
        self.assertTrue(self.store.profile(self.repo.key, self.dest)['editing_enabled'])

    def test_upgrade(self):
        seed_v3(self.store, self.repo.key, editing=True)
        before = self.store.decisions(self.repo.key, self.dest)
        self.assertEqual(self.authorize(Decisions('decline'))['state'], 'declined')
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), before)
        self.assertEqual(self.store.profile(self.repo.key, self.dest)['state'], 'upgrade_required')
        ask = Decisions('accept')
        self.assertIn('plan_id', self.authorize(ask, 'again'))
        self.assertTrue(ask.forms[0].retain_editing)
        self.assertTrue(self.store.profile(self.repo.key, self.dest)['editing_enabled'])

    def test_older_client_edit_disable_and_reenable(self):
        seed_v3(self.store, self.repo.key, editing=True)
        other = Store(self.store.path)

        def withdraw_and_restore(form):
            with other.transaction() as con:
                key = self.repo.key
                con.execute('INSERT INTO edit_generations VALUES (?, 1)', (key,))
                con.execute("DELETE FROM decisions WHERE repo=? AND provider LIKE 'implementation-v1/%'", (key,))
                con.execute("INSERT INTO decisions VALUES (?, 'implementation-v1/0/antigravity/personal-v3', "
                            "'', 'gemini-4-neon-high', 'enabled', NULL, NULL, NULL)", (key,))
            return 'accept'

        self.assertEqual(self.authorize(withdraw_and_restore)['state'], 'stale')
        self.assertEqual(self.store.profile(self.repo.key, self.dest)['state'], 'upgrade_required')
        self.assertNotIn('plan_id', self.authorize(self.fail))
        self.assertIn('plan_id', self.authorize(Decisions('accept'), 'new'))

    def test_prior_refusal_or_disable_needs_enable(self):
        for action in ('enable', 'enable_implementation', 'disable_implementation', 'disable'):
            with self.subTest(action=action):
                self.service.manage(self.host, action, Decisions('decline'))
                with self.assertRaises(Blocked):
                    self.authorize(self.fail, action)
                if action == 'enable':
                    self.service.manage(self.host, 'enable', Decisions('accept'))
                else:
                    self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
        self.assertIn('plan_id', self.authorize(Decisions('accept'), 'new'))

    def test_restricted_and_unavailable(self):
        for host in (replace(self.host, role='child'), replace(self.host, local_only=True)):
            with self.assertRaises(Blocked):
                self.authorize(self.fail, host=host)
        for request in ('', ' ', 'a\n', 'password=secretvalue'):
            with self.assertRaises(Blocked):
                self.authorize(self.fail, request)
        other = resolve(make_repo(self.home / 'other'), None)
        with self.assertRaises(Blocked):
            self.authorize(self.fail, worktree=other.worktree_id)
        for status in (Provider().status, personal_status(('missing_runtime',))):
            self.provider.status = status
            with self.assertRaises(Blocked):
                self.authorize(self.fail)
        self.provider.status = personal_status()
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.authorize(self.fail)

    def test_recheck_host_and_provider(self):
        linked = resolve(link(self.repo.root, self.home / 'linked'), None)

        def change_host(form):
            run(self.repo.root, 'checkout', '-qb', 'different')
            return 'accept'

        def change_provider(form):
            self.provider.status = personal_status(('missing_runtime',))
            return 'accept'

        self.assertNotIn('plan_id', self.authorize(change_host, worktree=linked.worktree_id))
        with self.assertRaisesRegex(Blocked, 'provider_not_ready'):
            self.authorize(change_provider, 'again')
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('missing', 'missing'))
        self.provider.status = personal_status()
        self.assertNotIn('plan_id', self.authorize(self.fail, 'again'))

    def test_simultaneous_clients(self):
        other = Service(Store(self.store.path), self.provider)
        overlaps = {'same-name': self.terms, 'shared-prerequisites': replace(self.terms, name='Catalog')}

        def decline_while_pending(form):
            for request, terms in overlaps.items():
                result = self.authorize(self.fail, request, service=other, terms=terms)
                self.assertEqual(result['state'], 'awaiting')
            return 'decline'

        self.assertEqual(self.authorize(decline_while_pending, 'original')['state'], 'declined')
        restarted = Service(Store(self.store.path), self.provider)
        for request, terms in overlaps.items():
            with self.subTest(request=request):
                ask = Decisions('decline')
                replay = self.authorize(ask, request, service=restarted, terms=terms)
                self.assertEqual(ask.forms, [])
                self.assertNotIn('plan_id', replay)
                with self.assertRaisesRegex(Blocked, 'plan_request_conflict'):
                    self.authorize(self.fail, request, terms=replace(terms, scope='expanded'))

        def concurrent(form):
            self.assertNotIn('plan_id', self.authorize(self.fail, request, service=other, terms=terms))
            self.assertNotIn('plan_id', self.authorize(self.fail, request + '-overlap', service=other, terms=terms))
            return 'accept'

        for request, terms in [('first', self.terms), ('second', replace(self.terms, name='Catalog'))]:
            self.assertIn('plan_id', self.authorize(concurrent, request, terms=terms))

    def test_invalidation_is_permanent(self):
        old = self.authorize(Decisions('accept'))['plan_id']
        self.store.disable_implementation(self.repo.key)
        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
        edit = self.store.edit_status(self.repo.key, self.dest)
        with self.store.transaction() as con, self.assertRaises(Blocked):
            self.service.plans.require_active(con, old, edit)
        self.assertNotIn('plan_id', self.authorize(self.fail))
        new = self.authorize(Decisions('accept'), 'again')['plan_id']
        self.assertNotEqual(old, new)
        with self.store.transaction() as con:
            self.service.plans.require_active(con, new, edit)
            with self.assertRaises(Blocked):
                self.service.plans.require_active(con, old, edit)

    def test_change_during_plan_only_form(self):
        self.service.manage(self.host, 'enable_implementation', Decisions('accept'))
        other = Service(Store(self.store.path), self.provider)

        def reenable(form):
            other.manage(self.host, 'disable_implementation', self.fail)
            other.manage(self.host, 'enable_implementation', Decisions('accept'))
            return 'accept'

        self.assertEqual(self.authorize(reenable)['state'], 'stale')
        self.assertNotIn('plan_id', self.authorize(self.fail))
        self.assertIn('plan_id', self.authorize(Decisions('accept'), 'again'))

    def test_first_status_after_plan_form_expiry_restores_both_grants(self):
        other = Service(Store(self.store.path), self.provider)
        for action in ('status', 'doctor'):
            with self.subTest(action=action), patch('crossreview.plans.time', return_value=100) as clock:
                def delayed_answer(form):
                    pending = other.manage(self.host, action, self.fail)
                    self.assertEqual(pending['profile']['state'], 'awaiting')
                    clock.return_value = 200
                    result = other.manage(self.host, action, self.fail)
                    self.assertEqual((result['grant'], result['implementation_grant'], result['profile']['state']),
                                     ('missing', 'missing', 'missing'))
                    return 'accept'

                self.assertEqual(self.authorize(delayed_answer, action)['state'], 'stale')
                self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('missing', 'missing'))

    def test_expiry_and_cancellation_during_finalization(self):
        with patch('crossreview.plans.time', return_value=100) as clock:
            def expired(form):
                clock.return_value = 200
                return 'accept'
            self.assertNotIn('plan_id', self.authorize(expired, 'expired'))
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('missing', 'missing'))

        def cancel_finalization(form):
            result = cancel_while_reader_blocks(self.store.path, self.cancel, self.service.plans.decide,
                                                form, 'accept', self.cancel, lambda: True)
            self.assertEqual(result['state'], 'cancelled')
            return 'accept'

        self.assertNotIn('plan_id', self.authorize(cancel_finalization))
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('missing', 'missing'))

    def test_bound_challenge(self):
        def wrong_form(form):
            for changed in (replace(form, terms=replace(self.terms, scope='expanded')),
                            replace(form, checkout=replace(form.checkout, ref=None)),
                            replace(form, token='different'), replace(form, policy='other'),
                            replace(form, dest=replace(form.dest, model='other'))):
                result = self.service.plans.decide(changed, 'accept', self.cancel, lambda: True)
                self.assertEqual(result['state'], 'stale')
            # The ordinary repository endpoint cannot separately accept the prerequisites.
            with self.assertRaises(Blocked):
                self.store.decide(form, 'accept')
            return 'decline'

        self.assertEqual(self.authorize(wrong_form)['state'], 'declined')
        self.assertEqual(self.store.decisions(self.repo.key, self.dest), ('missing', 'missing'))
