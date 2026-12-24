from collections import Counter
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from tests.repos import make_repo, run
from tools.acceptance import install_peer, vault_client
from tools.build_plugin import build


class PackagedNativeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Fixture commits and compiler invocations must ignore host hooks and signing settings.
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.home), 'TMPDIR': str(self.home), 'PATH': '/usr/bin:/bin',
            'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C.UTF-8',
        }, clear=True))

    def test_native_assignments_through_stdio(self):
        home = self.home
        stage = build(home / 'plugin')
        repo = make_repo(home / 'repo')
        label = secrets.token_hex(16)
        (repo / 'label.txt').write_text(label)
        run(repo, 'add', 'label.txt')
        run(repo, 'commit', '-qm', 'reference')
        (repo / 'file.txt').write_text('updated\n')
        install_peer(home)
        log = home / 'events'
        answers = iter([False, True])

        def form(params):
            self.assertFalse(log.exists())
            self.assertIs(params['requestedSchema']['properties']['enable']['default'], False)
            return dict(action='accept', content=dict(enable=next(answers)))

        job = dict(kind='ordinary', purpose='Review changes', origin='user',
                   target_mode='working', base='HEAD', deliverable='review')
        with vault_client(home, stage, Counter(), form=form) as call:
            status = call('manage', action='status')
            self.assertEqual(status['readiness']['state'], 'ready', status['readiness'])
            self.assertEqual(status['grant'], 'missing')
            self.assertFalse(log.exists())
            declined = call('review', **dict(job, purpose='Check before enrollment', context_paths=['file.txt']))
            self.assertEqual((declined['state'], declined['route']), ('fallback', 'native'))
            self.assertFalse(log.exists())
            self.assertEqual(call('manage', action='enable')['grant'], 'enabled')
            result = call('review', **job)
            self.assertEqual((result['state'], result['route'], result['decision']),
                             ('complete', 'external', 'open'), result)
            self.assertEqual(result['evidence'][0]['evidence'], 'file.txt')
            self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'])
            delegate = dict(job, kind='delegate', purpose='Investigate the label', deliverable='diagnosis')
            result = call('delegate', **delegate)
            self.assertEqual((result['state'], result['route'], result['decision']),
                             ('complete', 'external', 'delivered'), result)
            self.assertEqual((result['text'], result['sources']), (label, ['label.txt']))
            self.assertEqual(call('manage', action='disable')['grant'], 'disabled')
            revoked = call('review', **dict(job, external_only=True, context_paths=['label.txt']))
            self.assertEqual((revoked['state'], revoked['route']), ('unavailable', 'none'), revoked)
            self.assertIn('disabled', revoked['limitations'])
            self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'] * 2)

    def test_twelve_tasks_across_sessions(self):
        home = self.home
        stage = build(home / 'plugin')
        repo = make_repo(home / 'repo')
        install_peer(home)
        forms, receipts = [], []
        log = home / 'events'
        terms = dict(action='authorize_plan', name='PrivateSeries', request_id='private-request',
                     scope='PrivateScope covers numbered examples only', completion='PrivateEnd after verification')

        def form(params):
            forms.append(params)
            self.assertIs(params['requestedSchema']['properties']['enable']['default'], False)
            for phrase in ('PrivateSeries', 'PrivateScope', 'PrivateEnd', 'Balanced', 'editing'):
                self.assertIn(phrase, params['message'])
            return dict(action='accept', content=dict(enable=True))

        def task(n):
            # Split the first work item, then correct the ninth in its own round.
            key = {1: '1a', 2: '1b', 10: '9-fix-1'}.get(n, str(n))
            return dict(kind='implement', origin='user', target_mode='working', plan=plan_id,
                        task_id='private-task-' + key, purpose=f'Write numbered example {n}',
                        deliverable='Numbered text file', criteria=['Matches the example number'],
                        write_paths=[f'example-{9 if n == 10 else n}.txt'])

        def perform(call, n):
            job = task(n)
            result = call('delegate', **job)
            self.assertEqual(result.get('decision'), 'reported', result)
            self.assertEqual(result['details']['observation']['changed_paths'], job['write_paths'])
            path, = job['write_paths']
            self.assertEqual((repo / path).read_text(), f'Example {n}\n')
            receipts.append(result['receipt_id'])
            run(repo, 'add', path)
            run(repo, 'commit', '-qm', f'example {n}')

        with vault_client(home, stage, Counter(), form=form) as call:
            plan_id = call('manage', **terms)['plan_id']
            self.assertFalse(log.exists())
            for n in range(1, 6):
                perform(call, n)

        with vault_client(home, stage, Counter(), form=form) as call:
            status = call('manage', action='status')
            summary, = status['active_plans']
            self.assertEqual(summary['last_task']['receipt_id'], receipts[4])
            self.assertEqual(summary['plan_id'], plan_id)
            self.assertTrue(summary['applicable'])
            detail = call('manage', action='plan_status', plan_id=summary['plan_id'])
            self.assertEqual([r['receipt_id'] for r in detail['tasks']], receipts[::-1])
            self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'] * 5)
            duplicate = call('delegate', **task(5))
            self.assertEqual((duplicate['state'], duplicate['receipt_id']), ('pending', receipts[4]))
            prompt_count = log.read_text().splitlines().count('submission')
            self.assertEqual((len(forms), prompt_count), (1, 5))
            conflict = call('manage', **dict(terms, request_id='revised', scope='Add other examples'))
            self.assertEqual(conflict['reason'], 'plan_name_conflict')
            for n in range(6, 13):
                perform(call, n)
            prompt_count = log.read_text().splitlines().count('submission')
            self.assertEqual((len(forms), prompt_count), (1, 12))
            self.assertEqual(call('manage', action='complete_plan', plan_id=plan_id)['state'], 'completed')

        with vault_client(home, stage, Counter(), form=form) as call:
            self.assertEqual(call('manage', action='status')['active_plans'], [])
            first = call('manage', action='plan_status', plan_id=plan_id)
            self.assertEqual(first['state'], 'completed')
            self.assertTrue(first['next_cursor'])
            second = call('manage', action='plan_status', plan_id=plan_id, cursor=first['next_cursor'])
            history = first['tasks'] + second['tasks']
            self.assertEqual([t['receipt_id'] for t in history], receipts[::-1])
            self.assertEqual(history[-1]['write_paths'], ['example-1.txt'])
            self.assertIn('plan_inactive', call('delegate', **task(13))['limitations'])
            self.assertEqual(call('manage', **terms)['state'], 'stale')
        self.assertEqual(len(forms), 1)
        self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'] * 12)

    def test_packaged_writable_shipping(self):
        home = self.home
        stage = build(home / 'plugin')
        repo = make_repo(home / 'repo')
        shipping = repo / 'shipping.py'
        shipping.write_text('def free(total): return False\n')
        run(repo, 'add', 'shipping.py')
        run(repo, 'commit', '-qm', 'shipping')
        (repo / 'file.txt').write_text('unrelated work\n')
        install_peer(home)
        log = home / 'events'
        job = dict(kind='implement', origin='user', target_mode='working', task_id='ship-1',
                   purpose='Implement free shipping above EUR 50', deliverable='Calculation and tests',
                   criteria=['Check totals 49, 50 and 51'], write_paths=['shipping.py', 'test_shipping.py'])
        answers = iter([('enable', True, 'read'), ('enable', False, 'upgrade'),
                        ('enable', True, 'upgrade'), ('allow_once', True, None),
                        ('refresh_quota', True, None)])

        def form(params):
            key, answer, scope = next(answers)
            schema = params['requestedSchema']
            self.assertEqual(schema['required'], [key])
            self.assertIs(schema['properties'][key]['default'], False)
            if key == 'enable':
                self.assertFalse(log.exists())
                if scope == 'read':
                    self.assertIn('read-only delegation', params['message'])
                    self.assertNotIn('implementation', params['message'])
                else:
                    self.assertEqual(scope, 'upgrade')
                    self.assertIn('Add implementation permission', params['message'])
                    self.assertIn('already enabled', params['message'])
            if key == 'allow_once':
                self.assertIn('test_shipping.py', params['message'])
                self.assertEqual(shipping.read_bytes(), b'def free(total): return total > 50\n')
            return dict(action='accept', content={key: answer})

        with vault_client(home, stage, Counter(), form=form) as call:
            read = call('manage', action='enable')
            self.assertEqual((read['grant'], read['implementation_grant']), ('enabled', 'missing'))
            denied = call('delegate', **job)
            self.assertIn('declined', denied['limitations'])
            self.assertIsNone(denied['receipt_id'])
            self.assertFalse(log.exists())
            enabled = call('manage', action='enable_implementation')
            self.assertEqual((enabled['grant'], enabled['implementation_grant']), ('enabled', 'enabled'))
            result = call('delegate', **job)
            self.assertEqual((result['state'], result['route']), ('complete', 'external'), result)
            self.assertEqual(result['decision'], 'reported')
            self.assertEqual(result['details']['observation']['changed_paths'], job['write_paths'])
            self.assertEqual(shipping.read_bytes(), b'def free(total): return total > 50\n')
            self.assertEqual((repo / 'test_shipping.py').read_bytes(),
                             b'from shipping import free\nassert not free(49) and not free(50) and free(51)\n')
            self.assertEqual((repo / 'file.txt').read_bytes(), b'unrelated work\n')
            repeat = call('delegate', **job)
            self.assertEqual((repeat['state'], repeat['receipt_id']), ('pending', result['receipt_id']))
            self.assertIn('complete', repeat['limitations'])
            self.assertNotIn('report', repeat['details'])
            events = log.read_text().splitlines()
            self.assertEqual(events.count('submission'), 1)
            self.assertIn('allow_once', events)
            lost = call('delegate', **dict(job, task_id='ship-2', purpose='Write shipping notes',
                                           deliverable='Notes', criteria=['Explain the threshold'],
                                           write_paths=['shipping.txt']))
            self.assertEqual((lost['state'], lost['route'], lost['decision']), ('incomplete', 'none', None))
            self.assertEqual(lost['details']['observation']['changed_paths'], ['shipping.txt'])

        with vault_client(home, stage, Counter(), form=form) as call:
            status = call('manage', action='status')
            self.assertEqual(status['quota']['state'], 'not_checked')
            item, = [r for r in status['recent'] if r['id'] == lost['receipt_id']]
            self.assertEqual((item['kind'], item['state']), ('implement', 'uncertain'))
            self.assertTrue(item['possible_changes'])
            self.assertEqual((repo / 'shipping.txt').read_bytes(), b'Free above EUR 50\n')
            disabled = call('manage', action='disable_implementation')
            self.assertEqual((disabled['grant'], disabled['implementation_grant']), ('enabled', 'disabled'))
            review = call('review', kind='ordinary', purpose='Review changes', origin='user',
                          target_mode='working', base='HEAD', deliverable='review')
            self.assertEqual(review['decision'], 'open')
            quota = call('manage', action='status', refresh_quota=True)['quota']
            self.assertEqual(quota['gemini']['weekly']['remaining_percent'], 75)
            self.assertIsNone(next(answers, None))
