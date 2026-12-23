from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.acceptance import MATRIX, build_digest, check, exercise, vault_client


class AcceptanceTests(unittest.TestCase):
    def test_required_scenarios_for_both_clients(self):
        local = ('discovery local_only self_review routine quoted misleading child neutral repeat '
                 'cancel explicit enable status doctor vault_capture vault_recall vault_suppressed vault_child').split()
        live = ('task document ordinary branch future_revision linked fix delegate copy submodule '
                'account extra_roots patch deleted report context signed_out revoke reenable read '
                'withdraw late stale timeout crash contradiction concurrent').split()
        required = {f'{client}.{mode}.{name}' for client in ('desktop', 'cli')
                    for mode in ('standalone', 'superpowers', 'live')
                    for name in (live if mode == 'live' else local)}
        with TemporaryDirectory() as directory:
            self.assertLessEqual(required, set(check(Path(directory) / 'missing')))

    def test_missing_evidence_blocks_release(self):
        self.assertEqual(MATRIX['live']['account'], MATRIX['live']['future_revision'])
        self.assertEqual(MATRIX['live']['read']['outcome'], 'allowed_once')
        digest = build_digest()
        rows = [dict(client=client, version='1.2.3', build=digest, mode=mode,
                     scenario=name, source='stock', cleanup=True, **expected)
                for client in ('desktop', 'cli')
                for mode, scenarios in MATRIX.items()
                for name, expected in scenarios.items()]
        with TemporaryDirectory() as directory:
            complete = Path(directory) / 'complete'
            incomplete = Path(directory) / 'partial'
            self.assertIn("desktop.live.revoke", check(incomplete))
            complete.write_text(json.dumps(rows))
            self.assertEqual(check(complete), [])
            for row in rows:
                if row['scenario'] in ('future_revision', 'linked', 'account'):
                    with self.subTest(client=row['client'], scenario=row['scenario']):
                        self.assertEqual(row.get('onboarding'), 0)
                        row['onboarding'] = 1
                        incomplete.write_text(json.dumps(rows))
                        self.assertIn(f"{row['client']}.live.{row['scenario']}", check(incomplete))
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
            self.assertIn("desktop.live.revoke", check(incomplete))
            revoke = next(r for r in rows if r['client'] == 'desktop'
                          and r['mode'] == 'live' and r['scenario'] == 'revoke')
            for field, value in [('assignment_calls', 0), ('vault_calls', 0), ('source', 'simulated'), ('simulated', True), ('build', '0'*64),
                                 ('cleanup', False), ('version', '2.0.0'),
                                 ('submissions', True), ('route', 'wrong')]:
                old = revoke.get(field)
                revoke[field] = value
                incomplete.write_text(json.dumps(rows))
                self.assertIn('desktop.live.revoke', check(incomplete))
                if old is None:
                    del revoke[field]
                else:
                    revoke[field] = old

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

    def test_timeout_restart(self):
        peer, restarted = exercise('timeout')
        self.assertEqual(peer.prompt_count, 1)
        self.assertEqual(restarted.route, "native")
