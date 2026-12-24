import hashlib
import json
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import unittest
from unittest.mock import Mock, patch

from crossreview.acp import PersonalProvider, run_turn
from crossreview.isolation import _start
from crossreview.contracts import Blocked, Host
from crossreview.mcp import _Call, serve
from crossreview.plans import PlanTerms
from crossreview.provider import personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import edit_wire
from tests.fakes import Provider
from tests.repos import link, make_repo, run
from tests.test_acp import ALLOW, ALWAYS, permission, script
from tests.test_implementation import report
from tests.test_profile import seed_v3


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = make_repo(Path(temp.name) / 'repo')
        (root / 'file.txt').write_text('updated')
        self.meta = {'workspaces': {str(root): {}}}
        self.job = dict(kind='ordinary', purpose='check', origin='user',
                        target_mode='working', base='HEAD', deliverable='review')
        self.provider = Provider()
        self.service = Service(Store(root.parent / 'private/state'), self.provider)
        self.observation = dict(state='available', checked_at='2030-01-01T00:00:00+00:00',
                                gemini=dict(five_hour=None, weekly=None))
        self.service.read_quota = Mock(return_value=self.observation)
        client, server = socket.socketpair()
        client.settimeout(4)
        self.stream = client.makefile('rwb', buffering=0)
        client.close()
        self.forms = []

        def run():
            with server, server.makefile('rwb') as stream:
                self.exit = serve(stream, stream, self.service)

        self.thread = Thread(target=run, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.stream.close()
        self.thread.join(4)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.exit, 0)

    def send(self, **fields):
        self.stream.write(json.dumps(dict(jsonrpc='2.0', **fields)).encode() + b'\n')

    def read(self):
        msg = json.loads(self.stream.readline())
        self.assertEqual(msg['jsonrpc'], '2.0')
        if msg.get('method') == 'elicitation/create':
            self.forms.append(msg)
        return msg

    def init(self, forms=True):
        self.send(id=0, method='initialize', params=dict(protocolVersion='2025-11-25',
                  clientInfo=dict(name='test', version='1'),
                  capabilities={'elicitation': {'form': {}}} if forms else {}))
        self.instructions = self.read()['result']['instructions']
        self.send(method='notifications/initialized')

    def call(self, number, tool='review', **args):
        self.send(id=number, method='tools/call', params=dict(name=tool,
                  arguments=args or self.job, _meta={'x-codex-turn-metadata': self.meta}))

    def answer(self, enabled=True):
        form = self.read()
        schema = form['params']['requestedSchema']
        self.assertIs(schema['properties']['enable']['default'], False)
        self.assertIn('test-account', form['params']['message'])
        self.send(id=form['id'], result=dict(action='accept', content=dict(enable=enabled)))

    def result(self, number):
        msg = self.read()
        self.assertEqual(msg['id'], number)
        result = msg['result']
        self.assertEqual(json.loads(result['content'][0]['text']), result['structuredContent'])
        return result['structuredContent']

    def quota_form(self, number, action='status'):
        self.call(number, 'manage', action=action, refresh_quota=True)
        form = self.read()
        self.assertEqual(form.get('method'), 'elicitation/create', form)
        params = form['params']
        schema = params['requestedSchema']
        self.assertEqual(schema['required'], ['refresh_quota'])
        self.assertIs(schema['properties']['refresh_quota']['default'], False)
        self.assertNotIn('temporary CLI profile', params['message'])
        for word in ('Google', 'CLI sign-in', 'logs', 'cache', 'project', 'Codex'):
            self.assertIn(word, params['message'])
        return form['id']

    def approve_quota(self, number, action='status'):
        self.send(id=self.quota_form(number, action),
                  result=dict(action='accept', content=dict(refresh_quota=True)))
        return self.result(number)

    def test_missing_workflow_round_explains_how_to_form_the_first_request(self):
        self.init()
        self.call(1, **dict(self.job, origin='workflow', run='demo', gate='spec'))
        problem = self.result(1)
        self.assertEqual(problem['reason'], 'workflow_identity_required')
        self.assertEqual(problem.get('missing'), ['round'])
        self.assertIn('round=0', problem['hint'])
        self.assertEqual(self.forms, [])
        self.assertEqual(self.provider.prompt_count, 0)
        self.call(2, **dict(self.job, origin='workflow', round=1))
        self.assertEqual(self.result(2)['missing'], ['run', 'gate'])
        self.call(3, **dict(self.job, origin='workflow', run='demo', gate='spec', round=0))
        self.answer()
        self.assertEqual(self.result(3)['state'], 'complete')
        self.assertEqual(self.provider.prompt_count, 1)

    def test_quota_local_by_default(self):
        self.init()
        for i, action in enumerate(('status', 'doctor'), 1):
            self.call(i, 'manage', action=action)
            self.assertEqual(self.result(i).get('quota'), dict(state='not_checked'))
        self.service.read_quota.assert_not_called()

    def test_manage_plan_arguments(self):
        self.provider.status = personal_status()
        self.init()
        self.send(id=1, method='tools/list')
        schema = next(t['inputSchema'] for t in self.read()['result']['tools'] if t['name'] == 'manage')
        required = dict(name='Shipping', scope='Handlers only', completion='Tests pass', request_id='first')
        plan_id = 'pl_' + '0' * 32
        actions = dict(authorize_plan=(required, {'worktree_id', 'document'}),
                       plan_status=({}, {'plan_id', 'cursor'}),
                       complete_plan=({'plan_id': plan_id}, set()),
                       revoke_plan=({'plan_id': plan_id}, set()))
        branches = {b['properties']['action']['enum'][0]: b for b in schema.get('oneOf', [])}
        for action, (fields, optional) in actions.items():
            with self.subTest(action=action):
                self.assertIn(action, branches)
                branch = branches[action]
                self.assertFalse(branch['additionalProperties'])
                self.assertEqual(set(branch['required']), {'action', *fields})
                self.assertEqual(set(branch['properties']), {'action', *fields} | optional)
                invalid = [dict(fields, **{key: None}) for key in set(fields) | optional]
                invalid += [{k: v for k, v in fields.items() if k != key} for key in fields]
                invalid += [dict(fields, refresh_quota=flag) for flag in (True, False)]
                invalid += [dict(fields, extra=1)]
                for args in invalid:
                    self.call(2, 'manage', action=action, **args)
                    self.assertEqual(self.result(2)['reason'], 'invalid_arguments', args)
                original = self.meta
                self.meta = dict(original, role='child')
                self.call(3, 'manage', action=action, **fields)
                self.assertEqual(self.result(3)['reason'], 'restricted_controller')
                self.meta = original
        for action, args in [('plan_status', dict(plan_id='Shipping')), ('plan_status', dict(cursor=[])),
                             ('revoke_plan', dict(plan_id=' ')), ('complete_plan', dict(plan_id=3)),
                             ('status', dict(plan_id=plan_id)), ('authorize_plan', dict(required, worktree_id=[])),
                             ('authorize_plan', dict(required, request_id=' '))]:
            self.call(4, 'manage', action=action, **args)
            self.assertEqual(self.result(4)['reason'], 'invalid_arguments')
        self.meta['local_only'] = True
        self.call(5, 'manage', action='authorize_plan', **required)
        self.assertEqual(self.result(5)['reason'], 'restricted_controller')
        self.meta['workspaces']['/ambiguous'] = {}
        self.call(6, 'manage', action='plan_status')
        self.assertEqual(self.result(6)['reason'], 'ambiguous_workspace')
        self.assertFalse(self.forms)
        self.service.read_quota.assert_not_called()

    def test_linked_lifecycle(self):
        self.provider.status = personal_status()
        root = Path(next(iter(self.meta['workspaces'])))
        linked = link(root, root.with_name('linked'))
        clone = root.with_name('clone')
        run(root, 'clone', '-q', str(root), str(clone))
        self.init()
        fields = dict(action='authorize_plan', name='Shipping', scope='Handlers only', completion='Tests pass',
                      document='file.txt', request_id='request-1', worktree_id=resolve(linked, None).worktree_id)
        self.call(1, 'manage', **fields)
        form = self.read()
        self.assertEqual(form.get('method'), 'elicitation/create', form)
        self.assertIn(str(linked), form['params']['message'])
        self.send(id=form['id'], result=dict(action='accept', content=dict(enable=True)))
        plan_id = self.result(1)['plan_id']
        self.meta['request_id'] = 'another-transport'
        self.call(2, 'manage', **fields)
        self.assertEqual(self.result(2)['plan_id'], plan_id)
        run(root, 'worktree', 'remove', str(linked))
        self.provider.status = type(self.provider.status)('google', None, None, None, None, ('blocked',))
        for action in ('status', 'doctor'):
            self.call(3, 'manage', action=action)
            status = self.result(3)
            summary, = status['active_plans']
            self.assertEqual(summary['plan_id'], plan_id)
            self.assertNotIn('terms', summary)
            self.assertFalse(summary['applicable'])
            self.assertEqual(summary['reason'], 'unregistered-worktree')
            self.assertIn('disable_implementation', status['disable_guidance'])
        self.service.inspect = Mock(side_effect=AssertionError('local plan action inspected provider'))
        self.meta['workspaces'] = {str(clone): {}}
        for action in ('plan_status', 'revoke_plan'):
            self.call(4, 'manage', action=action, plan_id=plan_id)
            self.assertEqual(self.result(4), dict(reason='unknown_plan'))
        self.call(5, 'manage', action='plan_status')
        self.assertEqual(self.result(5)['plans'], [])
        self.meta.update(workspaces={str(root): {}}, local_only=True)
        self.call(6, 'manage', action='plan_status', plan_id=plan_id)
        detail = self.result(6)
        self.assertEqual(detail['plan_id'], plan_id)
        self.assertEqual(detail['terms']['scope'], 'Handlers only')
        self.call(7, 'manage', action='revoke_plan', plan_id=plan_id)
        closed = self.result(7)
        self.assertEqual(closed['state'], 'revoked')
        self.assertEqual(len(self.forms), 1)
        self.service.read_quota.assert_not_called()

    def test_reserved_vault_status_preserves_diagnostics_without_plan_history(self):
        self.provider.status = personal_status()
        root = Path(next(iter(self.meta['workspaces'])))
        with self.service.store.transaction() as con:
            self.service.store.reserve_vault(con, resolve(root, None).key)
        self.init()
        for action in ('status', 'doctor'):
            self.call(1, 'manage', action=action)
            data = self.result(1)
            self.assertEqual(data.get('grant'), 'disabled', data)
            self.assertEqual(data['active_plans'], [])
        self.call(2, 'manage', action='plan_status')
        self.assertEqual(self.result(2), dict(reason='vault_reserved'))

    def test_plan_form(self):
        self.provider.status = personal_status()
        root = Path(next(iter(self.meta['workspaces'])))
        host = Host(root, None, 'main', False)
        terms = PlanTerms('Checkout', 'Shipping only, exclude billing', 'Tests réussis', 'file.txt')

        def send(**message):
            self.forms.append(message['params'])
            call.answer = 'accept'
            call.ready.set()

        call = _Call(send, '2025-11-25', True, Lock())
        self.service.authorize_plan(host, terms, 'first', None, call.ask, call.cancel)
        self.assertEqual(len(self.forms), 1)
        form = self.forms[0]
        self.assertIs(form['requestedSchema']['properties']['enable']['default'], False)
        for text in (terms.name, terms.scope, terms.completion, terms.document, str(root),
                     resolve(root, None).head, 'refs/heads/', 'Google', 'Antigravity', 'gemini-4-neon-high',
                     'Balanced', 'editing', 'investigations', 'corrections', 'across chats', 'revoke_plan',
                     'disable_implementation', 'ignored', 'charges', 'paid fallback off'):
            self.assertIn(text, form['message'])
        too_big = PlanTerms('Catalog', '"' * 1024, '"' * 512)
        with self.assertRaises(Blocked):
            self.service.authorize_plan(host, too_big, 'second', None, call.ask, call.cancel)
        self.assertEqual(len(self.forms), 1)

    def test_quota_cache_visible_during_consent_and_after_decline(self):
        self.init()
        self.approve_quota(1)
        form = self.quota_form(2)
        cached = dict(self.observation, cached=True)
        self.call(3, 'manage', action='doctor')
        self.assertEqual(self.result(3)['quota'], cached)
        self.send(id=form, result=dict(action='decline'))
        self.assertEqual(self.result(2)['quota']['state'], 'unavailable')
        self.call(4, 'manage', action='status')
        self.assertEqual(self.result(4)['quota'], cached)
        self.service.read_quota.assert_called_once()

    def test_quota_cache_scope_and_expiry_despite_blocked_readiness(self):
        self.init()
        self.provider.status = type(self.provider.status)('google', None, None, None, None, ('blocked',))
        original = self.meta
        other = make_repo(Path(next(iter(original['workspaces']))).parent / 'other')
        with patch('crossreview.service.monotonic', create=True, return_value=100) as now:
            result = self.approve_quota(1, 'doctor')
            self.assertEqual(result['reasons'], ['blocked'])
            self.assertEqual(result['quota'], dict(self.observation, cached=False))
            for meta in (dict(workspaces={str(other): {}}), dict(original, role='child'),
                         dict(original, local_only=True)):
                self.meta = meta
                self.call(2, 'manage', action='status')
                self.assertEqual(self.result(2)['quota']['state'], 'not_checked')
            self.meta = original
            now.return_value = 399
            self.call(3, 'manage', action='status', refresh_quota=False)
            self.assertEqual(self.result(3)['quota'], dict(self.observation, cached=True))
            now.return_value = 400
            self.call(4, 'manage', action='doctor')
            self.assertEqual(self.result(4)['quota']['state'], 'not_checked')
        self.service.read_quota.assert_called_once()
        self.assertEqual(self.provider.prompt_count, 0)

    def test_quota_replaced_workspace(self):
        self.init()
        self.approve_quota(1)
        root = Path(next(iter(self.meta['workspaces'])))
        root.rename(root.with_name('old'))
        make_repo(root)
        self.call(2, 'manage', action='status')
        self.assertEqual(self.result(2)['quota']['state'], 'not_checked')

    def test_quota_requires_separate_one_shot_answer(self):
        self.init()
        self.call(1, 'manage', action='enable')
        self.answer()
        self.assertNotIn('quota', self.result(1))
        previous = self.quota_form(2)
        accepted = dict(action='accept', content=dict(refresh_quota=True))
        self.send(id=previous, result=accepted)
        self.assertEqual(self.result(2)['quota']['state'], 'available')
        for reply in (dict(action='decline'), dict(action='cancel'), dict(accepted, enable=True),
                      *(dict(action='accept', content=value) for value in (
                          dict(enable=True), dict(refresh_quota=False), dict(refresh_quota=1),
                          dict(refresh_quota=True, enable=True)))):
            current = self.quota_form(3)
            self.send(id=previous, result=accepted)
            self.send(id=current, result=reply)
            self.assertEqual(self.result(3)['quota']['state'], 'unavailable')
        current = self.quota_form(4)
        self.send(id=current, error=dict(code=-1, message='error'))
        self.assertEqual(self.result(4)['quota']['state'], 'unavailable')
        current = self.quota_form(5)
        self.send(method='notifications/cancelled', params=dict(requestId=5))
        self.send(id=current, result=accepted)
        self.assertEqual(self.result(5)['quota']['state'], 'unavailable')
        self.call(6, 'manage', action='disable')
        self.assertNotIn('quota', self.result(6))
        self.service.read_quota.assert_called_once()

    def test_quota_disconnect(self):
        self.init()
        self.quota_form(1)
        self.close()
        self.service.read_quota.assert_not_called()

    def test_quota_restricted(self):
        self.init()
        for meta in (dict(self.meta, local_only=True), dict(self.meta, role='child'),
                     dict(self.meta, noninteractive=True)):
            self.meta = meta
            self.call(1, 'manage', action='doctor', refresh_quota=True)
            result = self.result(1)
            self.assertEqual(result.get('state'), 'accessible')
            self.assertEqual(result['quota']['state'], 'unavailable')
        self.service.read_quota.assert_not_called()

    def test_quota_no_forms(self):
        self.init(forms=False)
        self.call(1, 'manage', action='status', refresh_quota=True)
        self.assertIn('grant', self.result(1))
        self.service.read_quota.assert_not_called()

    def test_quota_bad_arguments(self):
        self.init()
        for action, flag in (('enable', False), ('disable', True), ('doctor', 1),
                             ('status', 'true'), ('status', None)):
            self.call(1, 'manage', action=action, refresh_quota=flag)
            self.assertEqual(self.result(1)['reason'], 'invalid_arguments')
        self.service.read_quota.assert_not_called()

    def test_quota_failed_refresh_preserves_diagnostics(self):
        self.init()
        self.approve_quota(1)
        self.service.read_quota.side_effect = [dict(state='unavailable', reason='quota_invalid_output'),
                                               RuntimeError('private')]
        for i in (2, 3):
            result = self.approve_quota(i, 'doctor')
            self.assertEqual(result['state'], 'accessible')
            self.assertEqual(result['quota']['state'], 'unavailable')
            self.assertNotIn('private', json.dumps(result['quota']))

    def test_quota_in_flight_cancellation_and_no_duplicate(self):
        self.init()
        started = Event()

        def wait(cancel):
            started.set()
            cancel.wait(3)
            return self.observation

        self.service.read_quota.side_effect = wait
        self.send(id=self.quota_form(1), result=dict(action='accept', content=dict(refresh_quota=True)))
        self.assertTrue(started.wait(1))
        self.call(2, 'manage', action='doctor', refresh_quota=True)
        self.assertEqual(self.result(2)['quota']['state'], 'unavailable')
        self.send(method='notifications/cancelled', params=dict(requestId=1))
        self.assertEqual(self.result(1)['quota']['state'], 'unavailable')
        self.call(3, 'manage', action='status')
        self.assertEqual(self.result(3)['quota']['state'], 'not_checked')
        self.service.read_quota.assert_called_once()

    def test_vault_does_not_enroll(self):
        self.init()
        self.service.inspect = lambda: self.fail("provider discovery")
        self.call(1, "vault", action="status")
        self.assertFalse(self.result(1)["connected"])
        self.assertEqual(self.forms, [])
        self.assertEqual(self.provider.prompt_count, 0)

    def vault_fixture(self):
        root = self.service.store.path.parent.parent / 'vault'
        root.mkdir()
        run(root, 'init', '-q')
        (root / 'shared').mkdir()
        self.call(1, 'vault', action='status')
        generation = int(float(self.result(1)['generation']))
        self.call(2, 'vault', action='connect', generation=generation, path=str(root))
        connected = self.result(2)
        self.call(3, 'vault', action='adopt', generation=int(float(connected['generation'])),
                  collection='shared', identity=connected['unadopted']['shared'], listing=True)
        target = dict(generation=int(float(self.result(3)['generation'])), collection='shared', name='fact.md')
        save = dict(target, action='save', expected='absent', evidence='Confirmed by owner',
                    fields=dict(type='fact', title='Hours', description='Opening'), body='SyntheticSignal at dawn')
        return root, target, save

    def test_vault_filename_hint(self):
        self.init()
        root, target, save = self.vault_fixture()
        before = {p.name: p.read_bytes() for p in (root / 'shared').iterdir()}
        for number, (changes, hinted) in enumerate([
            ({'name': 'synthetic-secret-stem'}, True),
            ({'name': 'staging.MD'}, True),
            ({'name': '../escape'}, False),
            ({'name': 'unsafe/path'}, False),
            ({'name': 'unsafe\\path'}, False),
            ({'name': '.hidden'}, False),
            ({'name': 'index'}, False),
            ({'name': 'bad '}, False),
            ({'name': 'bad', 'action': 'unknown'}, False),
            ({'name': 'bad', 'generation': 'wrong'}, False),
            ({'name': 'fact.md', 'fields': {}}, False),
            ({'name': 'bad', 'fields': {}}, False),
        ], 4):
            with self.subTest(changes=changes):
                self.call(number, 'vault', **dict(save, **changes))
                message = self.read()
                self.assertEqual(message['id'], number)
                result = message['result']
                self.assertIs(result['isError'], True)
                data = result['structuredContent']
                self.assertEqual(json.loads(result['content'][0]['text']), data)
                self.assertEqual(data['reason'], 'invalid_arguments')
                if hinted:
                    self.assertIn('lowercase .md', data['hint'])
                    self.assertIn('staging.md', data['hint'])
                    self.assertNotIn('synthetic-secret-stem', json.dumps(result))
                else:
                    self.assertEqual(data, {'reason': 'invalid_arguments'})
        self.assertEqual({p.name: p.read_bytes() for p in (root / 'shared').iterdir()}, before)

    def test_vault_minimal_create_and_revision(self):
        self.init()
        self.service.inspect = Mock(side_effect=AssertionError('provider discovery'))
        root = self.service.store.path.parent.parent / 'vault'
        root.mkdir()
        run(root, 'init', '-q')
        self.call(1, 'vault', action='status')
        self.call(2, 'vault', action='connect', generation=self.result(1)['generation'], path=str(root))
        connected = self.result(2)
        self.call(3, 'vault', action='search', query='Hours')
        found = self.result(3)
        self.assertEqual(found['matches'], [])
        self.assertFalse(found['incomplete'])
        self.assertEqual(found['generation'], connected['generation'])
        self.call(4, 'vault', action='save', generation=found['generation'], collection='current',
                  name='fact.md', expected='absent', evidence='Confirmed by owner',
                  fields=dict(type='fact', title='Hours', description='Opening'), body='SyntheticSignal at dawn')
        created = self.result(4)
        self.assertEqual(created['outcome'], 'created')
        self.assertEqual(created['path'], 'projects/repo/fact.md')
        self.assertEqual(created['digest'], hashlib.sha256((root / created['path']).read_bytes()).hexdigest())
        self.call(5, 'vault', action='search', query='Hours')
        found = self.result(5)
        self.assertEqual(found['generation'], created['generation'])
        self.assertGreater(found['generation'], connected['generation'])
        match, = found['matches']
        target = dict(collection=match['collection'], name=match['name'], generation=found['generation'])
        self.call(6, 'vault', action='read', **target)
        current = self.result(6)
        self.call(7, 'vault', action='save', collection=current['collection'], name=current['name'],
                  generation=current['generation'], expected=current['digest'], fields={},
                  edit=dict(old='at dawn', new='at noon'))
        revised = self.result(7)
        self.assertEqual(revised['outcome'], 'updated')
        self.assertEqual(revised['path'], created['path'])
        self.assertNotEqual(revised['digest'], created['digest'])
        raw = (root / revised['path']).read_bytes()
        self.assertEqual(revised['digest'], hashlib.sha256(raw).hexdigest())
        self.assertIn(b'SyntheticSignal at noon', raw)
        self.assertIn(b'fact.md', (root / 'projects/repo/index.md').read_bytes())
        for result in (created, revised):
            self.assertIn(result['listing'], ('current', 'repaired'))
        self.assertEqual(self.forms, [])
        self.assertEqual(self.provider.prompt_count, 0)
        self.service.inspect.assert_not_called()
        with self.service.store.transaction() as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM decisions').fetchone()[0], 0)
            self.assertEqual(con.execute('SELECT COUNT(*) FROM receipts').fetchone()[0], 0)

    def test_vault_read_save_retire_and_hint(self):
        self.init()
        self.assertIn('vault_connected=false', self.instructions)
        root, target, save = self.vault_fixture()
        self.call(4, 'vault', **save)
        saved = self.result(4)
        self.assertEqual(saved['outcome'], 'created')
        self.call(5, 'vault', action='read', **target)
        self.assertIn('SyntheticSignal', self.result(5)['body'])
        self.call(6, 'vault', action='retire', expected=saved['digest'], **target)
        self.assertEqual(self.result(6)['outcome'], 'retired')
        reader = BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}\n')
        writer = BytesIO()
        serve(reader, writer, self.service)
        instructions = json.loads(writer.getvalue())['result']['instructions']
        self.assertIn('vault_connected=true', instructions)
        self.assertNotIn(str(root), instructions)
        self.assertNotIn('SyntheticSignal', instructions)
        self.assertIn('vault_connected=false', self.instructions)

    def test_vault_metadata_and_payload(self):
        self.init()
        root = self.service.store.path.parent.parent
        self.meta = {'workspaces': {str(root): {}}}
        self.call(1, 'vault', action='status')
        self.assertFalse(self.result(1)['connected'])
        self.call(2, 'vault', action='status', generation=0)
        self.assertEqual(self.result(2)['reason'], 'invalid_arguments')
        self.meta['role'] = 'child'
        self.call(3, 'vault', action='status')
        self.assertEqual(self.result(3)['reason'], 'child_controller')
        self.meta['role'] = 'forged'
        self.call(4, 'vault', action='status')
        self.assertEqual(self.result(4)['reason'], 'ambiguous_workspace')
        self.assertFalse(self.forms)

    def test_vault_multiple_workspaces(self):
        self.init()
        self.meta['workspaces']['/second'] = {}
        self.call(1, 'vault', action='status')
        self.assertEqual(self.result(1)['reason'], 'ambiguous_workspace')
        self.assertFalse(self.forms)

    def test_vault_cancel_queued_save(self):
        self.init()
        root, _, save = self.vault_fixture()
        lock = str(self.service.store.path) + '.vault.lock'
        script = ('import fcntl, sys; f = open(sys.argv[1], "r+b"); '
                  'fcntl.flock(f, fcntl.LOCK_EX); print("locked", flush=True); sys.stdin.read()')
        with subprocess.Popen([sys.executable, '-B', '-c', script, lock], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as holder:
            try:
                self.assertEqual(holder.stdout.readline(), b'locked\n')
                self.call(4, 'vault', **save)
                self.send(id=5, method='ping')
                self.assertEqual(self.read()['id'], 5)
                self.send(method='notifications/cancelled', params=dict(requestId=4))
                self.assertEqual(self.result(4)['reason'], 'cancelled')
                self.assertFalse((root / 'shared/fact.md').exists())
            finally:
                holder.stdin.close()

    def test_vault_locked_startup_and_broken_catalog(self):
        lock = Path(str(self.service.store.path) + '.vault.lock')
        lock.touch(mode=0o600)
        script = ('import fcntl, sys; f = open(sys.argv[1], "r+b"); '
                  'fcntl.flock(f, fcntl.LOCK_EX); print("locked", flush=True); sys.stdin.read()')
        with subprocess.Popen([sys.executable, '-B', '-c', script, str(lock)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as holder:
            try:
                self.assertEqual(holder.stdout.readline(), b'locked\n')
                self.init()
                self.assertIn('vault_connected=false', self.instructions)
            finally:
                holder.stdin.close()
        lock.chmod(0o644)
        self.call(1, 'vault', action='status')
        self.assertEqual(self.result(1)['reason'], 'state_unreadable')
        self.call(2)
        self.answer()
        self.assertEqual(self.result(2)['state'], 'complete')

    def test_blocked_enable_explains_without_enrollment(self):
        self.init()
        with patch('shutil.which', return_value=None):
            self.provider.status = PersonalProvider().inspect_provider()
        self.call(1, 'manage', action='enable')
        result = self.read()['result']
        self.assertTrue(result['isError'])
        data = result['structuredContent']
        self.assertEqual(data['reason'], 'provider_not_ready')
        self.assertEqual(data.get('reasons'), ['provider_unavailable'])
        self.assertIn('agy', data['readiness']['summary'])
        self.call(2, 'manage', action='status')
        status = self.result(2)
        self.assertNotEqual(status['grant'], 'enabled')
        self.assertEqual(status['mode'], 'personal')
        self.assertEqual(status['readiness']['state'], 'blocked')
        self.call(3)
        assignment = self.result(3)
        self.assertEqual(assignment['limitations'], ['provider_unavailable'])
        self.assertIn('agy', assignment['details']['summary'])
        self.assertEqual(self.forms, [])

    def test_blocked_assignments_keep_all_reasons_and_route_only_once(self):
        self.init()
        with patch('shutil.which', return_value='/synthetic/agy'):
            self.provider.status = PersonalProvider().inspect_provider()
        self.job['purpose'] = 'PRIVATE'
        receipt = None
        for number, (tool, extra, state, route) in enumerate((
                ('review', {}, 'fallback', 'native'),
                ('review', {}, 'pending', 'none'),
                ('review', dict(external_only=True), 'unavailable', 'none'),
                ('delegate', dict(kind='delegate'), 'unavailable', 'none')), 1):
            with self.subTest(number=number):
                self.call(number, tool, **dict(self.job, **extra))
                data = self.result(number)
                self.assertEqual((data['state'], data['route']), (state, route))
                self.assertIsNone(data['decision'])
                if number == 1:
                    receipt = data['receipt_id']
                    self.assertTrue(receipt)
                else:
                    self.assertEqual(data['receipt_id'], receipt if number == 2 else None)
                self.assertEqual(data['limitations'], ['untrusted_installation'])
                self.assertEqual(data['details']['mode'], 'personal')
                summary = data['details']['summary'].lower()
                self.assertIn('blocked', summary)
                self.assertIn('installation', summary)
                self.assertIn('no request', summary)
                self.assertIn('antigravity', summary)
                self.assertIn('this attempt', summary)
                if route == 'native':
                    self.assertIn('one independent local review', summary)
                    self.assertIn('no review', summary)
                else:
                    self.assertNotIn('one independent local review', summary)
                self.assertNotIn('PRIVATE', json.dumps(data))
        self.assertFalse(self.forms)
        self.assertEqual(self.provider.prompt_count, 0)
        self.service.read_quota.assert_not_called()

    def test_investigation_discovery_and_upgrade_boundary(self):
        self.legacy_editing()
        self.init()
        self.send(id=1, method='tools/list')
        tools = {t['name']: t for t in self.read()['result']['tools']}
        self.assertIn('controller', tools['delegate']['inputSchema']['properties']['origin']['enum'])
        self.assertNotIn('controller', tools['review']['inputSchema']['properties']['origin']['enum'])
        for guidance in (self.instructions, tools['delegate']['description']):
            self.assertIn('origin=controller', guidance)
            self.assertIn('Balanced', guidance)
        self.call(2, 'delegate', **dict(self.job, kind='delegate', origin='controller'))
        out = self.result(2)
        self.assertEqual(out['route'], 'none')
        self.assertIn('upgrade_required', out['limitations'])
        self.assertFalse(self.forms)
        self.assertEqual(self.provider.prompt_count, 0)
        self.service.read_quota.assert_not_called()

    def test_implementation_discovery(self):
        self.init()
        self.send(id=1, method='tools/list')
        descriptions = {t['name']: t['description'] for t in self.read()['result']['tools']}
        for term in ('kind=implement', 'kind=delegate', 'consent', 'no local fallback'):
            self.assertIn(term, descriptions['delegate'].lower())
        for term in ('named plan', 'fresh native Codex reviewer', 'preimages', 'independently',
                     'implementation_grant', 'task_id', 'write_paths', 'include_existing'):
            self.assertIn(term, self.instructions)

    def test_implementation_actions_and_boundary(self):
        self.provider.status = personal_status()
        self.init()
        self.send(id=1, method='tools/list')
        tools = {t['name']: t['inputSchema'] for t in self.read()['result']['tools']}
        for action in ('enable_implementation', 'disable_implementation'):
            self.assertIn(action, tools['manage']['properties']['action']['enum'])
            for extra in (dict(enable=True), dict(implementation_grant='enabled'),
                          dict(refresh_quota=False), dict(refresh_quota=True)):
                self.call(2, 'manage', action=action, **extra)
                self.assertEqual(self.result(2)['reason'], 'invalid_arguments')
        metadata = self.meta
        for changes in (dict(local_only=True), dict(role='child'), dict(role='forged'),
                        dict(role=None), dict(workspaces={'/one': {}, '/two': {}})):
            self.meta = dict(metadata, **changes)
            self.call(3, 'manage', action='enable_implementation')
            self.assertTrue(self.read()['result']['isError'])
        self.assertFalse(self.forms)
        self.service.read_quota.assert_not_called()

    def assert_balanced_disclosures(self, message):
        for phrase in ('Balanced', 'automatic independent reviews', 'relevant read-only investigations',
                       'private project source', 'commits', 'diffs', 'docs', 'reports', 'tests', 'evidence',
                       'Google through Antigravity', 'retain', 'linked worktrees', 'unchanged', 'ignored',
                       'untracked', 'without asking', 'future sign-ins', 'paid fallback off'):
            self.assertIn(phrase, message)

    def legacy_editing(self):
        self.provider.status = personal_status()
        root = Path(next(iter(self.meta['workspaces'])))
        seed_v3(self.service.store, resolve(root, None).key, editing=True)

    def test_upgrade_forms_and_effective_enable(self):
        self.legacy_editing()
        self.init()
        for action, reply, expected in (('enable', 'cancel', 'upgrade_required'),
                                        ('enable_implementation', 'decline', 'declined'),
                                        ('enable', 'accept', 'active')):
            self.call(1, 'manage', action=action)
            form = self.read()
            self.assertEqual(form.get('method'), 'elicitation/create', form)
            params = form['params']
            self.assertIs(params['requestedSchema']['properties']['enable']['default'], False)
            message = params['message']
            self.assert_balanced_disclosures(message)
            for phrase in ('Upgrade', 'keep existing editing permission', 'disable_implementation', 'interruption'):
                self.assertIn(phrase, message)
            self.send(id=form['id'], result=dict(action=reply, content=dict(enable=True)))
            result = self.read()['result']
            self.assertEqual(result['isError'], reply != 'accept')
            data = result['structuredContent']
            self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'enabled'))
            self.assertEqual(data['profile']['state'], expected)
            self.assertEqual(data['profile']['editing_enabled'], reply == 'accept')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_unsupported_upgrade_does_not_report_old_grants_as_success(self):
        self.legacy_editing()
        self.init(forms=False)
        for action in ('enable', 'enable_implementation'):
            self.call(1, 'manage', action=action)
            result = self.read()['result']
            self.assertTrue(result['isError'])
            self.assertEqual(result['structuredContent']['consent'], 'unsupported')
        self.call(2, 'manage', action='status')
        self.assertEqual(self.result(2)['profile']['state'], 'upgrade_required')
        self.assertFalse(self.forms)

    def test_implementation_forms(self):
        self.provider.status = personal_status()
        self.init()
        for combined in (True, False):
            self.call(1, 'manage', action='enable_implementation')
            form = self.read()
            params = form['params']
            schema = params['requestedSchema']
            self.assertEqual(schema['required'], ['enable'])
            self.assertIs(schema['properties']['enable']['default'], False)
            message = params['message']
            self.assert_balanced_disclosures(message)
            root = next(iter(self.meta['workspaces']))
            for phrase in (root, 'worktree', 'linked worktrees', 'Google', 'Antigravity',
                           'requested model gemini-4-neon-high', 'sign-in', 'switch', 'existing CLI profile',
                           'full worktree', 'retain', 'commands', 'edit', 'quota', 'charges are possible',
                           'paid fallback off', 'until disabled', 'interruption', 'choose', 'implementation'):
                self.assertIn(phrase, message)
            if combined:
                self.assertIn('reviews', message)
                self.assertIn('investigation', message)
            else:
                self.assertIn('already enabled', message)
            self.send(id=form['id'], result=dict(action='accept', content=dict(enable=True)))
            data = self.result(1)
            self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'enabled'))
            self.meta['role'] = 'main'
            self.call(2, 'manage', action='disable_implementation')
            data = self.result(2)
            self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'disabled'))
        self.assertEqual(len(self.forms), 2)
        self.service.read_quota.assert_not_called()

    def test_implementation_decline_and_forgery(self):
        self.provider.status = personal_status()
        self.init()
        self.call(1, 'manage', action='enable')
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        self.assertEqual(self.result(1)['implementation_grant'], 'missing')
        for answer in (dict(enable=False), dict(enable=1), dict(enable=True, edit=True)):
            self.call(2, 'manage', action='enable_implementation')
            self.send(id=self.read()['id'], result=dict(action='accept', content=answer))
            result = self.read()['result']
            self.assertTrue(result['isError'])
            data = result['structuredContent']
            self.assertEqual((data['grant'], data['implementation_grant']), ('enabled', 'declined'))

    def test_personal_consent(self):
        self.provider.status = personal_status()
        self.init()
        self.call(1, 'manage', action='enable', enable=True)
        self.assertEqual(self.result(1)['reason'], 'invalid_arguments')
        self.call(2, 'manage', action='enable')
        params = self.read()['params']
        self.assertIs(params['requestedSchema']['properties']['enable']['default'], False)
        message = params['message']
        self.assert_balanced_disclosures(message)
        for phrase in ('Google', 'Antigravity', 'requested model gemini-4-neon-high',
                       'account', 'switch', 'linked worktrees', 'unchanged', 'miss',
                       'retain', 'charges are possible', 'existing CLI profile', 'ignored', 'hooks',
                       'full worktree', 'permissions',
                       'existing desktop sign-in', 'bus', 'network',
                       'quota', 'read-only', '$crossreview disable', next(iter(self.meta['workspaces']))):
            self.assertIn(phrase, message)
        self.assertNotIn('temporary cli profile', message.lower())
        self.assertNotIn('test-account', message)
        self.assertNotIn('overages disabled', message)
        self.send(id=self.forms[0]['id'], result=dict(action='accept', content=dict(enable=True)))
        self.assertEqual(self.result(2)['grant'], 'enabled')
        self.call(3, 'manage', action='status')
        status = self.result(3)
        self.assertEqual(status['grant'], 'enabled')
        self.assertIsNone(status['account'])
        self.assertIsNone(status['session_model'])
        self.assertIn('session', status['readiness']['summary'])
        self.service.read_quota.assert_not_called()

    def native_peer(self, mode):
        @contextmanager
        def launch(root, dest, authorized):
            self.assertTrue(authorized())
            peer = _start([sys.executable, '-B', 'tests/fixtures/acp_peer.py', mode], root)
            try:
                yield peer
            finally:
                peer.shutdown()

        self.provider.status = personal_status()
        self.service.launch = launch
        self.service.turn = run_turn

    def native_review(self, *allow, interactive=True):
        call = dict(toolCallId='tool', kind='execute', title='Run tests',
                    rawInput=dict(command='run tests'), rawOutput='private output')
        steps = [permission(i, call, allow=answer) for i, answer in enumerate(allow, 10)]
        self.native_peer(script(steps, self.provider.text))
        self.init()
        if not interactive:
            self.call(2, 'manage', action='enable')
            self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
            self.assertEqual(self.result(2)['grant'], 'enabled')
            self.meta.update(interactive=False)
        self.call(1)
        if not interactive:
            return
        enrollment = self.read()
        self.send(id=enrollment['id'], result=dict(action='accept', content=dict(enable=True)))
        return enrollment['id']

    def test_saved_enrollment_cannot_answer_noninteractive_permission(self):
        self.native_review(False, interactive=False)
        result = self.result(1)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['metadata'].get('permission_reasons'), ['permission_noninteractive'])
        self.assertNotIn('consent', result)
        self.assertEqual(len(self.forms), 1)

    def test_permission_unsupported_after_enrollment(self):
        call = dict(toolCallId='tool', title='Run tests')
        self.native_peer(script([permission(1, call)], self.provider.text))
        root = Path(next(iter(self.meta['workspaces'])))
        self.service.manage(Host(root, None, 'main', False), 'enable', lambda _: 'accept')
        self.init(forms=False)
        self.call(1)
        result = self.result(1)
        self.assertEqual(result['state'], 'complete')
        self.assertEqual(result['metadata'].get('permission_reasons'), ['permission_form_unavailable'])
        self.assertNotIn('consent', result)
        self.assertFalse(self.forms)

    def test_permission_preflight_reasons_survive_edit_eof(self):
        call = dict(toolCallId='private-call-id', title='Create file', kind='edit')
        steps = [permission(10, call, options=[ALWAYS]),
                 permission(11, call, options=[ALLOW, dict(ALLOW, optionId='private-id')]),
                 permission(12, call, options=[dict(ALLOW, name=42)]),
                 permission(13, dict(toolCallId='private-call-id')),
                 permission(14, dict(call, rawInput=dict(text='private-body' * 2000)))]
        self.native_peer(script(steps, None))
        self.init()
        self.call(1, 'delegate', **dict(edit_wire(), write_paths=['test_postage.py']))
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        result = self.result(1)
        self.assertEqual(len(self.forms), 1)
        self.assertEqual((result['state'], result['route'], result['decision']), ('incomplete', 'none', None))
        self.assertEqual(result['details']['observation']['changed_paths'], [])
        self.assertTrue(result['metadata']['prompt_sent'])
        reasons = ['permission_option_missing', 'permission_option_ambiguous', 'permission_options_invalid',
                   'permission_details_invalid', 'permission_details_too_large']
        self.assertEqual(result['limitations'], ['acp_incomplete', *reasons])
        self.assertEqual(result['metadata']['permission_reasons'], reasons)
        self.assertNotIn('private-', json.dumps(result))
        self.call(2, 'manage', action='status')
        recent = self.result(2)['recent'][0]
        self.assertEqual((recent['id'], recent['state']), (result['receipt_id'], 'uncertain'))

    def test_permission_oversized_edit_reason_survives_prompt_error(self):
        write = dict(toolCallId='write', title='Create file', kind='edit',
                     rawInput=dict(text='private-body' * 2000))
        error = dict(id=3, error=dict(code=-32603, message='private-provider-error'))
        self.native_peer(script([permission(10, write), dict(message=error)], None))
        self.init()
        self.call(1, 'delegate', **dict(edit_wire(), write_paths=['test_postage.py']))
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        result = self.result(1)
        self.assertEqual(len(self.forms), 1)
        self.assertEqual(result['state'], 'incomplete')
        self.assertEqual(result['limitations'], ['acp_invalid_result', 'permission_details_too_large'])
        self.assertEqual(result['metadata']['permission_reasons'], ['permission_details_too_large'])
        self.assertNotIn('private-', json.dumps(result))

    def test_permission_decline_on_cancelled_investigation(self):
        step = permission(10, dict(toolCallId='tool', title='Read file'))
        self.native_peer('permissions:' + json.dumps(dict(steps=[step], text='partial', stopReason='cancelled')))
        self.init()
        self.call(1, 'delegate', **dict(self.job, kind='delegate'))
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        self.send(id=self.read()['id'], result=dict(action='decline'))
        result = self.result(1)
        self.assertEqual((result['state'], result['route'], result['decision']), ('unavailable', 'none', None))
        self.assertEqual(result['limitations'], ['acp_incomplete', 'permission_declined'])
        self.assertEqual(result['consent'], 'accept')
        self.assertNotIn('partial', json.dumps(result))

    def test_permission_malformed_decline_is_not_a_valid_client_decline(self):
        step = permission(10, dict(toolCallId='tool', title='Optional check'))
        self.native_peer(script([step], report(status='unchanged', changed_paths=[])))
        self.init()
        self.call(1, 'delegate', **dict(edit_wire(), write_paths=['test_postage.py']))
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        self.send(id=self.read()['id'], result=dict(action='decline', content='private-error'))
        result = self.result(1)
        self.assertEqual((result['state'], result['decision']), ('complete', 'reported'))
        self.assertEqual(result['metadata']['permission_reasons'], ['permission_invalid_response'])
        self.assertNotIn('private-error', json.dumps(result))

    def test_permission_error_on_empty_review(self):
        self.provider.text = ''
        self.native_review(False)
        self.send(id=self.read()['id'], error=dict(code=-32603, message='private-error'))
        result = self.result(1)
        self.assertEqual(result['limitations'], ['acp_incomplete', 'permission_form_error'])
        self.assertEqual(result['consent'], 'accept')
        self.assertNotIn('private-error', json.dumps(result))

    def test_permission_cancellation_survives_closed_peer_input(self):
        step = permission(10, dict(toolCallId='tool', title='Read file'))
        self.native_peer(script([dict(step, close_input=True)]))
        self.init()
        self.call(1)
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        self.send(id=self.read()['id'], result=dict(action='cancel'))
        result = self.result(1)
        self.assertEqual(result['limitations'], ['acp_transport_failed', 'permission_cancelled'])
        self.assertIsNone(result['decision'])

    def test_permission_complete_new_file_requires_separate_approval_after_inspection(self):
        path = 'test_postage.py'
        body = 'from shipping import free_postage\n' + ''.join(
            f'assert free_postage({value}) is False\n' for value in range(90))
        read = dict(toolCallId='read', title='Inspect shipping', kind='read', rawInput=dict(path='shipping.py'))
        write = dict(toolCallId='write', title='Add tests', kind='edit', rawInput=dict(path=path, text=body),
                     content=[dict(type='diff', path=path, newText=body)])
        self.native_peer(script([permission(10, read, allow=True), permission(11, write, allow=True)], None))
        self.init()
        self.call(1, 'delegate', **dict(edit_wire(), write_paths=[path]))
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        inspect = self.read()
        self.assertIn('shipping.py', inspect['params']['message'])
        self.send(id=inspect['id'], result=dict(action='accept', content=dict(allow_once=True)))
        edit = self.read()
        self.assertNotEqual(edit['id'], inspect['id'])
        self.assertEqual(edit['params']['requestedSchema']['required'], ['allow_once'])
        details = json.loads(edit['params']['message'].split('\n\n', 1)[1])
        self.assertEqual(details['rawInput'], dict(path=path, text=body))
        self.assertEqual(details['identicalFields'], {'content[0].newText': 'rawInput.text'})
        self.send(id=edit['id'], result=dict(action='accept', content=dict(allow_once=True)))
        result = self.result(1)
        self.assertEqual(result['limitations'], ['acp_incomplete'])
        self.assertNotIn('permission_reasons', result['metadata'])
        self.assertNotIn('free_postage', json.dumps(result))

    def test_permission_requires_fresh_correlated_form_each_time(self):
        previous = self.native_review(True, False, False, False, False, True)
        accept = dict(action='accept', content=dict(allow_once=True))
        for answer in (accept, dict(action='decline'), dict(action='cancel'),
                       dict(action='accept', content=dict(allow_once=1)),
                       dict(action='accept', content=dict(enable=True)), accept):
            form = self.read()
            self.assertEqual(form.get('method'), 'elicitation/create', form)
            params = form['params']
            self.assertIs(params['requestedSchema']['properties']['allow_once']['default'], False)
            for detail in ('Antigravity', 'run tests', 'execute'):
                self.assertIn(detail, params['message'])
            self.assertNotIn('private output', params['message'])
            self.assertNotEqual(form['id'], previous)
            self.send(id=previous, result=accept)
            self.send(id=form['id'], result=answer)
            previous = form['id']
        result = self.result(1)
        self.assertEqual(result['decision'], 'open')
        self.assertEqual(result['metadata'].get('permission_reasons'),
                         ['permission_declined', 'permission_cancelled', 'permission_invalid_response'])
        self.assertEqual(result['consent'], 'accept')
        self.assertNotIn('observed_reads', result['metadata'])
        self.assertNotIn('run tests', json.dumps(result))

    def test_disable_ends_pending_permission_without_form_answer(self):
        self.native_review(True)
        form = self.read()
        self.assertEqual(form.get('method'), 'elicitation/create', form)
        self.call(2, 'manage', action='disable')
        results = {msg['id']: msg['result']['structuredContent'] for msg in (self.read(), self.read())}
        self.assertEqual(results[2]['grant'], 'disabled')
        self.assertNotEqual(results[1]['state'], 'complete')

    def test_cancel_during_pending_permission_ignores_late_accept(self):
        self.native_review(True)
        form = self.read()
        self.assertEqual(form.get('method'), 'elicitation/create', form)
        self.send(method='notifications/cancelled', params=dict(requestId=1))
        self.send(id=form['id'], result=dict(action='accept', content=dict(allow_once=True)))
        result = self.result(1)
        self.assertEqual(result['state'], 'pending')
        self.assertEqual(result['consent'], 'accept')

    def test_cancel_pending_permission_with_saved_enrollment(self):
        self.native_peer(script([permission(10, dict(toolCallId='tool', title='Run tests'))]))
        self.init()
        self.call(1, 'manage', action='enable')
        self.send(id=self.read()['id'], result=dict(action='accept', content=dict(enable=True)))
        self.assertEqual(self.result(1)['grant'], 'enabled')
        self.call(2)
        self.assertEqual(self.read()['params']['requestedSchema']['required'], ['allow_once'])
        self.send(method='notifications/cancelled', params=dict(requestId=2))
        result = self.result(2)
        self.assertEqual(result['state'], 'pending')
        self.assertNotIn('consent', result)

    def test_permission_timeout_cancels_only_that_choice(self):
        with patch('crossreview.mcp.FORM_TIMEOUT', 0.3):
            self.native_review(False, True)
            expired = self.read()
            self.assertEqual(expired.get('method'), 'elicitation/create', expired)
            next_form = self.read()
            self.send(id=expired['id'], result=dict(action='accept', content=dict(allow_once=True)))
            self.send(id=next_form['id'], result=dict(action='accept', content=dict(allow_once=True)))
            result = self.result(1)
            self.assertEqual(result['state'], 'complete')
            self.assertEqual(result['metadata'].get('permission_reasons'), ['permission_timeout'])

    def test_malformed_enable_reply(self):
        self.init()
        for reply in (dict(action='accept', content=dict(enable=True), extra=True),
                      dict(action='accept', content=dict(enable=True), _meta=False),
                      dict(action='accept', content=dict(enable=1)),
                      dict(action='accept', content=dict(enable=True, refresh_quota=True))):
            self.call(1, 'manage', action='enable')
            self.send(id=self.read()['id'], result=reply)
            self.assertEqual(self.result(1)['grant'], 'missing')

    def test_stdio_consent(self):
        self.init()
        self.send(id=1, method='tools/list')
        tool_names = {tool['name'] for tool in self.read()['result']['tools']}
        self.assertEqual(tool_names, {"review", "delegate", "manage", "vault"})
        self.call(2)
        self.send(id=self.read()['id'], result=dict(action='decline'))
        self.assertEqual(self.result(2)['route'], 'native')
        self.call(3)
        self.assertEqual(self.result(3)['state'], 'pending')
        forms_after_decline_and_repeat = len(self.forms)
        self.assertEqual(forms_after_decline_and_repeat, 1)
        provider = self.provider
        self.assertEqual(provider.prompt_count, 0)
        self.call(4, 'manage', action='enable')
        self.answer()
        self.assertEqual(self.result(4)['grant'], 'enabled')
        self.provider.status = None
        self.service.inspect = lambda: self.fail('unexpected sign-in')
        self.call(5, 'manage', action='disable')
        self.assertEqual(self.result(5)['grant'], 'disabled')

    def test_false_and_forgery(self):
        self.init()
        self.call(1, 'manage', action='enable', accepted=True)
        self.assertTrue(self.read()['result']['isError'])
        self.call(2)
        self.answer(False)
        self.assertNotEqual(self.result(2)['state'], 'complete')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_metadata(self):
        self.init()
        for i, meta in enumerate(({}, {'workspaces': {'/a': {}, '/b': {}}},
                                  dict(self.meta, local_only=True), dict(self.meta, role='child')), 1):
            self.meta = json.dumps(meta)
            self.call(i)
            self.assertTrue(self.read()['result']['isError'])
        self.assertFalse(self.forms)

    def assert_fallback_once(self, reason):
        result = self.result(1)
        self.assertEqual(result['consent'], reason)
        self.assertEqual((result['state'], result['route']), ('fallback', 'native'))
        self.call(2)
        repeat = self.result(2)
        self.assertEqual((repeat['state'], repeat['receipt_id']), ('pending', result['receipt_id']))
        self.assertEqual(self.provider.prompt_count, 0)

    def test_form_cancel_remains_pending(self):
        self.init()
        self.call(1)
        self.send(id=self.read()['id'], result=dict(action='cancel'))
        self.assertEqual(self.result(1)['state'], 'pending')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_unsupported_external_only(self):
        self.init(False)
        self.call(1, **dict(self.job, external_only=True))
        self.assertEqual(self.result(1)['state'], 'unavailable')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_unsupported(self):
        self.init(False)
        self.call(1)
        self.assert_fallback_once('unsupported')

    def test_noninteractive(self):
        self.init()
        self.meta.update(interactive=False)
        self.call(1)
        self.assert_fallback_once('noninteractive')

    def test_timeout(self):
        self.init()
        with patch('crossreview.mcp.FORM_TIMEOUT', 0.1):
            self.call(1)
            self.read()
            self.assert_fallback_once('timeout')

    def test_wrong_id_and_cancel(self):
        self.init()
        self.call(1)
        form = self.read()
        self.send(id=form['id'] + 'X', result=dict(action='accept', content=dict(enable=True)))
        self.send(method='notifications/cancelled', params=dict(requestId=1))
        result = self.result(1)
        self.assertEqual(result['state'], 'pending')
        self.assertEqual(result['consent'], 'cancelled')
        self.assertEqual(self.provider.prompt_count, 0)

    def test_disconnect(self):
        self.init()
        self.call(1)
        self.assertIn('params', self.read())
        self.close()
        self.assertEqual(self.provider.prompt_count, 0)

    def test_negative(self):
        self.init()
        self.call(1)
        self.answer()
        result = self.read()['result']
        self.assertFalse(result['isError'])
        self.assertEqual(result['structuredContent']['decision'], 'open')

    def test_delegate(self):
        self.init()
        self.provider.text = json.dumps(dict(kind='delegate', text='Draft text',
                                             sources=['file.txt'], limitations=[]))
        self.meta = json.dumps(self.meta)
        self.call(1, 'delegate', **dict(self.job, kind='delegate', deliverable='draft'))
        self.answer()
        self.assertEqual(self.result(1)['text'], 'Draft text')

    def test_cancel_provider(self):
        self.init()
        self.provider.silent = True
        self.call(1)
        self.answer()
        self.assertTrue(self.provider.started.wait(3))
        self.call(2, 'manage', action='doctor')
        self.assertIn('diagnostic_isolation', self.result(2))
        self.send(method='notifications/cancelled', params=dict(requestId=1))
        self.assertEqual(self.result(1)['state'], 'pending')
        self.assertTrue(self.provider.terminated)

    def test_bad_frames(self):
        self.send(id=1, method='initialize', params=dict(protocolVersion='unknown'))
        self.assertIn('error', self.read())
        self.init()
        self.send(id=True, method='tools/list')
        self.assertIn('error', self.read())
        self.stream.write(b'{"jsonrpc":"2.0","id":1,"id":2,"method":"tools/list"}\n')
        self.assertIn('error', self.read())

    def test_oversize(self):
        self.init()
        with patch('crossreview.mcp.MAX_FRAME', 1024):
            self.send(id=1, method='ping')
            self.read()
            self.send(id=2, method='ping', params=dict(extra='x' * 1024))
            self.assertIn('error', self.read())

    def test_forged_boolean(self):
        self.init()
        self.call(1)
        self.answer(1)
        self.assertEqual(self.result(1)['consent'], 'invalid_response')
        self.assertEqual(self.provider.prompt_count, 0)


class EntryTests(unittest.TestCase):
    def test_external_state(self):
        with TemporaryDirectory() as temp:
            def start(home):
                return subprocess.run([sys.executable, '-B', '-m', 'crossreview'],
                                      cwd=Path(__file__).resolve().parents[1] / 'plugin',
                                      input=b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
                                      env={'HOME': str(home)}, capture_output=True, timeout=4)

            result = start(temp)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)['result'], {})
            root = make_repo(Path(temp) / 'repo')
            self.assertEqual(start(root).returncode, 1)
            self.assertFalse((root / '.local').exists())
