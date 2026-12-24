from collections import Counter
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.acceptance import MATRIX, build_digest, check, exercise, vault_client


class AcceptanceTests(unittest.TestCase):
    def test_required_scenarios_for_both_clients(self):
        local = ('discovery local_only self_review routine quoted misleading child neutral repeat '
                 'cancel explicit enable status doctor vault_capture vault_recall vault_suppressed vault_child').split()
        required = {f'{client}.{mode}.{name}' for client in ('desktop', 'cli')
                    for mode in ('standalone', 'superpowers') for name in local}
        required.update({'desktop.live.implement', 'cli.simulated.implement',
                         'cli.simulated.interruption'})
        with TemporaryDirectory() as directory:
            self.assertEqual(required, set(check(Path(directory) / 'missing')))

    def test_stock_evidence_distinguishes_live_and_simulated_writing(self):
        digest = build_digest()
        rows = [dict(client=client, version='1.2.3', build=digest, mode=mode,
                     scenario=name, source='stock', cleanup=True, **expected)
                for client in ('desktop', 'cli')
                for mode in ('standalone', 'superpowers')
                for name, expected in MATRIX[mode].items()]
        common = dict(version='1.2.3', build=digest, source='stock', cleanup=True, submissions=1)
        edit = dict(scenario='implement', route='external', decision='reported', outcome='complete',
                    consent=True, changed=True, verified=True, unexpected_paths=0)
        desktop = dict(common, **edit, client='desktop', mode='live', simulated=False,
                       authorized=True, model='gemini-4-neon-high', useG1Credits=False)
        cli = dict(common, **edit, client='cli', mode='simulated', simulated=True)
        recovery = dict(common, client='cli', mode='simulated', simulated=True,
                        scenario='interruption', route='none', decision=None, outcome='incomplete',
                        receipt='uncertain', partial_edit_preserved=True)
        rows.extend([desktop, cli, recovery])
        with TemporaryDirectory() as directory:
            complete = Path(directory) / 'complete'
            incomplete = Path(directory) / 'partial'
            complete.write_text(json.dumps(rows))
            self.assertEqual(check(complete), [])
            for row in (desktop, cli, recovery):
                key = '.'.join((row['client'], row['mode'], row['scenario']))
                incomplete.write_text(json.dumps([r for r in rows if r is not row]))
                self.assertIn(key, check(incomplete))
                incomplete.write_text(json.dumps(rows + [row]))
                self.assertIn(key, check(incomplete))
            for row, field, value in (
                    (desktop, 'simulated', True), (desktop, 'authorized', False),
                    (desktop, 'useG1Credits', True), (desktop, 'model', 'other'),
                    (desktop, 'decision', 'delivered'), (desktop, 'consent', False),
                    (desktop, 'changed', False), (desktop, 'unexpected_paths', 1),
                    (cli, 'simulated', False), (cli, 'verified', False),
                    (recovery, 'partial_edit_preserved', False), (recovery, 'receipt', 'complete'),
                    (recovery, 'route', 'native'), (recovery, 'submissions', 2)):
                with self.subTest(field=field, client=row['client']):
                    old = row[field]
                    row[field] = value
                    incomplete.write_text(json.dumps(rows))
                    self.assertIn('.'.join((row['client'], row['mode'], row['scenario'])), check(incomplete))
                    row[field] = old
            incomplete.write_text(json.dumps(rows + [dict(desktop, client='cli')]))
            self.assertIn('cli.live.implement', check(incomplete))
            script = Path(__file__).resolve().parents[1] / 'tools/acceptance.py'
            result = subprocess.run([sys.executable, '-IB', script, 'check', '--evidence', complete],
                                    check=True, text=True, capture_output=True)
            self.assertIn('SKIP cli.live', result.stdout)
            self.assertIn('PASS', result.stdout)

    def test_optional_desktop_trials_and_vault_evidence(self):
        digest = build_digest()
        rows = [dict(client=client, version='1.2.3', build=digest, mode=mode,
                     scenario=name, source='stock', cleanup=True, **expected)
                for client, modes in [('desktop', ('standalone', 'superpowers', 'live')),
                                      ('cli', ('standalone', 'superpowers', 'simulated'))]
                for mode in modes for name, expected in MATRIX[mode].items()]
        with TemporaryDirectory() as directory:
            complete = Path(directory) / 'complete'
            incomplete = Path(directory) / 'partial'
            complete.write_text(json.dumps(rows))
            self.assertEqual(check(complete), [])
            for row in rows:
                if row['scenario'] in ('future_revision', 'linked', 'account'):
                    self.assertEqual(row['onboarding'], 0)
                    row['onboarding'] = 1
                    incomplete.write_text(json.dumps(rows))
                    self.assertIn(f"desktop.live.{row['scenario']}", check(incomplete))
                    row['onboarding'] = 0
            for row in rows:
                if row['scenario'] not in ('vault_capture', 'vault_recall', 'vault_suppressed', 'vault_child'):
                    continue
                key = '.'.join((row['client'], row['mode'], row['scenario']))
                for field in ('vault_calls', 'assignment_calls', 'calls'):
                    old = row.pop(field)
                    incomplete.write_text(json.dumps(rows))
                    self.assertIn(key, check(incomplete))
                    for value in (True, -1, 1.0, '1', 0 if old else 1):
                        row[field] = value
                        incomplete.write_text(json.dumps(rows))
                        self.assertIn(key, check(incomplete))
                    row[field] = old
                if row['vault_calls']:
                    row['vault_calls'] = 7
            complete.write_text(json.dumps(rows))
            self.assertEqual(check(complete), [])
            incomplete.write_text(json.dumps([r for r in rows if r['client'] == 'cli']))
            self.assertIn("desktop.live.implement", check(incomplete))
            desktop = next(r for r in rows if r['client'] == 'desktop' and r['scenario'] == 'implement')
            for field, value in [('assignment_calls', 0), ('vault_calls', 0), ('source', 'simulated'),
                                 ('build', '0'*64),
                                 ('cleanup', False), ('version', '2.0.0'),
                                 ('submissions', True), ('route', 'wrong')]:
                old = desktop.get(field)
                desktop[field] = value
                incomplete.write_text(json.dumps(rows))
                self.assertIn('desktop.live.implement', check(incomplete))
                if old is None:
                    del desktop[field]
                else:
                    desktop[field] = old

    def test_vault_across_processes(self):
        from tools.acceptance import vault_scenario
        with TemporaryDirectory() as temp:
            result = vault_scenario(Path(temp))
        self.assertEqual(result["procedure"], "Release then smoke")
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(result["assignment_calls"], 0)
        self.assertGreater(result["vault_calls"], 0)

    def test_vault_session_request_ids(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            launcher = home / 'launch.py'
            launcher.write_text("""\
import json
import sys
last = -1
for line in sys.stdin:
    request = json.loads(line)
    if 'id' not in request:
        continue
    ident = request['id']
    if type(ident) is not int or ident <= last:
        print(json.dumps({'id': ident, 'error': {'message': 'duplicate request'}}), flush=True)
        continue
    last = ident
    if request['method'] == 'tools/list':
        result = {'tools': [{'name': name} for name in ('review', 'delegate', 'manage', 'vault')]}
    else:
        result = {'structuredContent': {'id': ident}}
    if request.get('params', {}).get('arguments', {}).get('action') == 'mismatch':
        ident += 1
    print(json.dumps({'id': ident, 'result': result}), flush=True)
""")
            with vault_client(home, home, Counter()) as client:
                left = client('vault', action='status')
                right = client('vault', action='status')
                self.assertGreater(right['id'], left['id'])
                with self.assertRaises(RuntimeError):
                    client('vault', action='mismatch')

    def test_vault_evidence(self):
        with TemporaryDirectory() as temp:
            missing = check(Path(temp) / "missing")
        self.assertIn("desktop.superpowers.vault_recall", missing)
        self.assertIn("cli.standalone.vault_capture", missing)

    def test_plan_recovery_and_reuse(self):
        from tools.acceptance import plan_scenario
        with TemporaryDirectory() as temp:
            result = plan_scenario(Path(temp))
        self.assertEqual(result['dispositions'], ['revoked', 'active'])
        self.assertEqual(result['partial']['state'], 'uncertain')
        self.assertEqual(result['partial']['write_paths'], ['shipping.txt'])
        self.assertEqual(result['submissions'], 1)
        self.assertEqual(result['forms'], 3)

    def test_timeout_restart(self):
        peer, restarted = exercise('timeout')
        self.assertEqual(peer.prompt_count, 1)
        self.assertEqual(restarted.route, "native")
