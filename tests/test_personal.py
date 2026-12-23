"""Offline repository-wide consent using synthetic sign-ins and local Git fixtures."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from crossreview.provider import personal_destination, personal_status, require_ready
from crossreview.contracts import Blocked, Host
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run
from tests.test_personal_runtime import SyntheticRuntime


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

    def test_narrow_personal_opt_in_requires_new_consent_from_linked_checkout(self):
        linked = link(self.host.primary, self.home / 'linked')
        (linked / 'file.txt').write_text('linked checkout')
        host = replace(self.host, primary=linked)
        with self.store.transaction() as con:
            con.execute("INSERT INTO decisions VALUES (?, 'antigravity/personal-v1', '', ?, "
                        "'enabled', NULL, NULL, NULL)", (self.repo.key, 'gemini-4-neon-high'))
        service = Service(Store(self.store.path), self.provider)
        self.assertEqual(service.manage(host, 'status', self.fail)['grant'], 'missing')
        self.assertEqual(service.execute(host, self.job, self.ask, Event()).state, 'complete')
        self.assertEqual(len(self.ask.forms), 1)
        self.assertEqual(self.service.manage(self.host, 'status', self.fail)['grant'], 'enabled')
        self.service.manage(self.host, 'disable', self.fail)
        self.assertEqual(service.manage(host, 'status', self.fail)['grant'], 'disabled')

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


class PersonalIntegrationTests(SyntheticRuntime):
    def setUp(self):
        super().setUp()
        root = make_repo(self.home / 'repo')
        (root / 'file.txt').write_text('updated')
        self.host = Host(root, 'review', 'main', False)
        self.job = replace(case('ordinary'), base='HEAD', head=None, target_mode='working', context_paths=())
        self.store = Store(self.home / 'private/state')
        self.ask = Decisions('accept')

    def prompts(self):
        path = self.profile / 'turns'
        return path.read_text().splitlines() if path.exists() else []

    def assignment_peer(self, version='1.6.1', model='gemini-4-neon-high'):
        fixtures = Path(__file__).with_name('fixtures')
        data = json.loads((fixtures / 'replies.json').read_text().replace('src.py', 'file.txt'))
        replies = dict(ordinary=data['ordinary']['negative']['body'], delegate=data['delegate']['draft']['body'])
        code = (fixtures / 'personal_peer.py').read_text()
        return self.peer(code + f'run({version!r}, {model!r}, {replies!r})')

    def test_personal_end_to_end(self):
        with self.assignment_peer() as provider:
            service = Service(self.store, provider)
            for kind in ('ordinary', 'delegate'):
                host = replace(self.host, request_id=kind)
                job = replace(self.job, kind=kind)
                outcome = service.execute(host, job, self.ask, Event())
                self.assertEqual(outcome.state, 'complete')
                self.assertEqual(outcome.route, 'external')
                self.assertTrue(outcome.metadata['possibly_disclosed'])
                if kind == 'ordinary':
                    self.assertEqual(outcome.decision, 'open')
                    self.assertEqual(outcome.evidence[0].evidence, 'file.txt')
                else:
                    self.assertEqual(outcome.decision, 'delivered')
                    self.assertEqual(outcome.sources, ('file.txt',))
                duplicate = service.execute(host, job, self.ask, Event())
                self.assertEqual((duplicate.state, duplicate.route), ('pending', 'none'))
                self.assertEqual(duplicate.receipt_id, outcome.receipt_id)
            self.assertEqual([form.dest for form in self.ask.forms], [self.dest])
            self.assertEqual(self.prompts(), ['ordinary', 'delegate'])

    def test_selected_linked_checkout_used_for_native_and_acp_cwd(self):
        target = link(self.host.primary, self.home / 'linked')
        (target / 'file.txt').write_text('linked checkout')
        (target / '.gitignore').write_text('ignored')
        (target / 'ignored').write_text('ignored marker')
        job = replace(self.job, worktree_id=resolve(target, None).worktree_id)
        with self.assignment_peer() as provider:
            outcome = Service(self.store, provider).execute(self.host, job, self.ask, Event())
        self.assertEqual(outcome.state, 'complete')
        self.assertEqual(self.prompts(), ['ordinary'])

    def test_revocation_and_cancel_during_launch_authorization(self):
        for reason in ('cancel', 'disable'):
            cancel = Event()
            with self.subTest(reason=reason), self.assignment_peer() as provider:
                service = Service(self.store, provider)
                host = replace(self.host, request_id=reason)
                (host.primary / 'file.txt').write_text(reason)

                def interrupt(root, destination, launch):
                    def authorize():
                        if not launch.authorize():
                            return False
                        if reason == 'cancel':
                            cancel.set()
                        else:
                            service.manage(host, 'disable', self.fail)
                        return True
                    return provider.launch(root, destination, replace(launch, authorize=authorize))

                service.launch = interrupt
                result = service.execute(host, self.job, self.ask, cancel)
                self.assertIs(result.metadata['possibly_disclosed'], False)
                self.assertNotEqual(result.state, 'complete')
                self.assertFalse(self.prompts())

    def test_default_requires_fresh_consent_before_native_launch(self):
        with self.store.transaction() as con:
            con.execute("INSERT INTO decisions VALUES (?, 'antigravity/personal-v2', '', ?, "
                        "'enabled', NULL, NULL, NULL)", (resolve(self.host.primary, None).key, self.dest.model))
        with self.assignment_peer():
            service = Service(self.store)
            with patch('crossreview.isolation._start', side_effect=self.fail) as start:
                self.assertEqual(service.manage(self.host, 'status', self.fail)['grant'], 'missing')
                self.assertEqual(service.execute(self.host, self.job, Decisions('cancel'), Event()).state, 'pending')
                self.assertEqual(service.manage(self.host, 'enable', self.ask)['grant'], 'enabled')
                self.assertEqual(len(self.ask.forms), 1)
                start.assert_not_called()
            restarted = Service(Store(self.store.path))
            self.assertEqual(restarted.execute(self.host, self.job, self.fail, Event()).state, 'complete')
            self.assertEqual(self.prompts(), ['ordinary'])
            restarted.manage(self.host, 'disable', self.fail)
            with patch('crossreview.isolation._start') as start:
                result = restarted.execute(replace(self.host, request_id='disabled'), self.job, self.fail, Event())
                self.assertIn('disabled', result.limitations)
                start.assert_not_called()

    def test_matching_anonymous_version_is_independent_of_grant(self):
        with self.assignment_peer(), patch('crossreview.service.doctor_version',
                                           return_value=('1.6.1', dict(state='verified'))):
            doctor = Service(self.store).manage(self.host, 'doctor', self.fail)
            self.assertEqual(doctor['version'], '1.6.1')
            self.assertEqual(doctor['grant'], 'missing')
            self.assertEqual(doctor['readiness']['state'], 'ready')
            self.assertIsNone(doctor['session_model'])
            self.assertFalse(self.prompts())

    def test_exposure_begins_at_personal_launch_before_prompt(self):
        for version, model, code in (('1.6.0', 'gemini-4-neon-high', 'unsupported_version'),
                                     ('1.6.1', 'other', 'acp_model_mismatch')):
            with self.subTest(version=version), self.assignment_peer(version, model) as provider:
                host = replace(self.host, request_id=version)
                outcome = Service(self.store, provider).execute(host, self.job, self.ask, Event())
                self.assertEqual(outcome.route, 'native')
                self.assertTrue(outcome.metadata['possibly_disclosed'])
                self.assertIn(code, outcome.limitations)
                self.assertNotIn('no request', outcome.details['summary'].lower())
                self.assertFalse(self.prompts())

    def test_restricted_requests_cannot_enroll_or_prompt(self):
        with self.assignment_peer() as provider:
            service = Service(self.store, provider)
            for reason, host in (('restricted_controller', replace(self.host, local_only=True)),
                                 ('restricted_controller', replace(self.host, role='child')),
                                 ('vault_reserved', self.host)):
                if reason == 'vault_reserved':
                    with self.store.transaction() as con:
                        self.store.reserve_vault(con, resolve(host.primary, None).key)
                with self.assertRaisesRegex(Blocked, reason):
                    service.manage(host, 'enable', self.ask)
                self.assertIn(reason, service.execute(host, self.job, self.ask, Event()).limitations)
                self.assertNotEqual(service.manage(host, 'status', self.fail)['grant'], 'enabled')
            self.assertFalse(self.ask.forms)
            self.assertFalse(self.prompts())
