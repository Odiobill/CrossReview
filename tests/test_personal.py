"""Offline repository-wide consent using synthetic sign-ins and local Git fixtures."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from crossreview.provider import personal_destination, personal_status, require_ready
from crossreview.contracts import Blocked, Host
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run


class PersonalTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        root = make_repo(self.home / 'repo')
        self.repo = resolve(root, None)
        self.host = Host(root, 'first', 'main', False)
        (root / 'file.txt').write_text('updated')
        self.job = replace(case('ordinary'), base=self.repo.head, head=None,
                           target_mode='working', context_paths=())
        self.store = Store(self.home / 'private/state')
        self.provider = Provider()
        self.provider.status = personal_status()
        self.service = Service(self.store, self.provider)
        self.ask = Decisions('accept')

    def execute(self):
        return self.service.execute(self.host, self.job, self.ask, Event())

    def test_personal_grant_scope(self):
        dest = personal_destination()
        self.assertIsNone(personal_destination().account_key)
        self.assertIsNone(self.provider.status.account_key)
        self.assertIsNone(self.provider.status.credits_protected)
        self.assertIsNone(self.provider.status.model)
        self.assertIsNone(self.provider.status.version)
        self.assertEqual(require_ready(self.provider.status), dest)
        self.provider.status = replace(self.provider.status, account_key='synthetic-first')
        first = self.execute()
        self.assertEqual(first.state, 'complete')
        self.assertEqual(self.ask.forms[0].dest, dest)
        self.assertNotIn('synthetic-first', repr(first))

        linked = link(self.host.primary, self.home / 'linked')
        (linked / 'file.txt').write_text('changed')
        second = Provider()
        second.status = replace(personal_status(), account_key='synthetic-second')
        restarted = Service(Store(self.store.path), second)
        host = replace(self.host, primary=linked, request_id='second')
        status = restarted.manage(host, 'status', self.fail)
        self.assertEqual(status['grant'], 'enabled')
        self.assertIsNone(status['account'])
        self.assertIsNone(status['session_model'])
        self.assertNotIn('synthetic-second', repr(status))
        self.assertEqual(restarted.execute(host, self.job, self.ask, Event()).state, 'complete')
        self.assertEqual(restarted.execute(host, self.job, self.ask, Event()).state, 'pending')
        self.assertEqual(second.prompt_count, 1)
        self.assertEqual(len(self.ask.forms), 1)
        self.assertNotIn(b'synthetic-', self.store.path.read_bytes())
        self.assertEqual(self.store.status(self.repo.key, replace(dest, model='other')).decision, 'missing')
        clone = self.home / 'clone'
        run(self.host.primary, 'clone', '-q', '--local', '.', str(clone))
        self.assertEqual(restarted.manage(replace(host, primary=clone), 'status', self.fail)['grant'], 'missing')

    def test_personal_revocation(self):
        linked = link(self.host.primary, self.home / 'linked')
        other = Service(Store(self.store.path), self.provider)
        host = replace(self.host, primary=linked)
        self.provider.silent = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(self.execute)
            self.assertTrue(self.provider.started.wait(4))
            self.assertEqual(other.manage(host, 'status', self.fail)['recent'][0]['state'], 'submitted')
            self.assertEqual(other.manage(host, 'disable', self.fail)['grant'], 'disabled')
            self.assertNotEqual(future.result(4).state, 'complete')
        self.assertTrue(self.provider.terminated)
        self.assertEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'disabled')
        self.assertEqual(self.execute().state, 'pending')
        self.assertEqual(self.provider.prompt_count, 1)
        self.assertEqual(len(self.ask.forms), 1)

    def test_late_result_after_reenable(self):
        def revoke():
            self.service.manage(self.host, 'disable', self.fail)
            self.service.manage(self.host, 'enable', Decisions('accept'))

        self.provider.before_return = revoke
        result = self.execute()
        self.assertEqual(result.route, 'native')
        self.assertIsNone(result.decision)
        self.assertTrue(result.metadata['possibly_disclosed'])
        self.assertEqual(self.provider.prompt_count, 1)

    def test_legacy_grants_never_authorize_personal_use(self):
        dest = personal_destination()
        for account in ('', 'personal-v1', 'antigravity/personal-v1'):
            legacy = replace(dest, account_key=account)
            grant = self.store.decide(self.store.begin(self.repo.key, legacy, 'old', True), 'accept')
            self.assertTrue(self.store.current(grant))
        self.assertEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'missing')
        self.assertEqual(self.execute().state, 'complete')
        self.assertEqual(len(self.ask.forms), 1)
        self.assertTrue(self.store.current(grant))

    def test_prior_decline_requires_manual_approval(self):
        legacy = require_ready(Provider().status)
        self.store.decide(self.store.begin(self.repo.key, legacy, 'old', False), 'decline')
        self.assertEqual(self.execute().route, 'native')
        self.assertFalse(self.ask.forms)
        self.assertEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'declined')
        self.assertEqual(self.service.manage(self.host, 'enable', self.ask)['grant'], 'enabled')
        self.assertEqual(self.store.status(self.repo.key, legacy).decision, 'declined')

    def test_cancelled_and_unavailable_forms_do_not_reprompt_same_assignment(self):
        for answer, state in (('cancel', 'pending'), ('form_unavailable', 'fallback')):
            self.host = replace(self.host, request_id=answer)
            self.ask = Decisions(answer)
            self.assertEqual(self.execute().state, state)
            self.assertIn(self.execute().state, ('pending', 'fallback'))
            self.assertEqual(len(self.ask.forms), 1)
            self.assertEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'missing')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_reserved_repository_cannot_enroll(self):
        with self.store.transaction() as con:
            self.store.reserve_vault(con, self.repo.key)
        with self.assertRaisesRegex(Blocked, 'vault_reserved'):
            self.service.manage(self.host, 'enable', self.ask)
        self.assertIn('vault_reserved', self.execute().limitations)
        self.assertFalse(self.ask.forms)

    def test_blockers_prevent_enrollment_and_dispatch(self):
        for invalid in (personal_status(('missing_runtime',)),
                        replace(self.provider.status, reasons=None),
                        replace(self.provider.status, credits_protected=False),
                        replace(self.provider.status, model='other'),
                        replace(self.provider.status, provider='other'),
                        replace(self.provider.status, version='malformed')):
            with self.subTest(invalid=invalid):
                self.provider.status = invalid
                with self.assertRaisesRegex(Blocked, 'provider_not_ready'):
                    self.service.manage(self.host, 'enable', self.ask)
                self.assertNotEqual(self.execute().state, 'complete')
        self.assertFalse(self.ask.forms)
        self.assertEqual(self.provider.prompt_count, 0)

    def test_saved_approval_survives_missing_runtime_without_allowing_dispatch(self):
        self.service.manage(self.host, 'enable', self.ask)
        self.provider.status = personal_status(('missing_runtime',))
        status = self.service.manage(self.host, 'status', self.fail)
        self.assertEqual(status['grant'], 'enabled')
        self.assertEqual(status['readiness']['state'], 'blocked')
        self.assertIn('missing_runtime', self.execute().limitations)
        self.assertEqual(self.provider.prompt_count, 0)
