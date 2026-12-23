import json
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from crossreview.contracts import Blocked
from tools.provider_preflight import preflight


@contextmanager
def peer(mode):
    script = '''
import json, sys, time
mode = sys.argv[1]
first = json.loads(input())
assert first == {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': 1, 'clientCapabilities': {}}}
if mode == 'timeout':
    time.sleep(10)
if mode == 'malformed':
    print('SECRET', flush=True)
    sys.exit()
result = {'protocolVersion': {'protocol': True, 'protocol_float': 1.0}.get(mode, 1), 'agentInfo': {'name': 'Antigravity ACP Server', 'version': '1.5.30'}}
if mode == 'identity':
    result['agentInfo']['name'] = 'SECRET'
if mode == 'digits':
    result['agentInfo']['version'] = '１.5.30'
if mode == 'length':
    result['agentInfo']['version'] = '123456.5.30'
if mode == 'version':
    result['agentInfo']['version'] = 'SECRET'
print(json.dumps({'jsonrpc': '2.0', 'id': 9 if mode == 'initialize_id' else 1, 'result': result}), flush=True)
if mode == 'doctor':
    assert not sys.stdin.read(), 'unexpected additional request'
    sys.exit()
second = json.loads(input())
assert second == {'jsonrpc': '2.0', 'id': 2, 'method': 'session/new', 'params': {'cwd': '/project', 'mcpServers': []}}
reply = {'jsonrpc': '2.0', 'id': 9 if mode == 'session_id' else 2}
if mode == 'success':
    reply['result'] = {'sessionId': 'SECRET'}
else:
    reply['error'] = {'code': -32000, 'message': 'Authentication required' if mode != 'wrong_error' else 'SECRET'}
print(json.dumps(reply), flush=True)
assert not sys.stdin.read(), 'unexpected additional request'
'''
    with subprocess.Popen([sys.executable, '-I', '-c', script, mode], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            yield SimpleNamespace(stdin=child.stdin, stdout=child.stdout, root=Path('/project'))
        finally:
            child.stdin.close()
            if mode in ('doctor', 'good', 'success', 'session_id', 'wrong_error'):
                assert child.wait(timeout=2) == 0
            else:
                child.kill()
                child.wait(timeout=2)


class PreflightTests(unittest.TestCase):
    def test_synthetic_peers(self):
        for mode in ('good', 'success', 'session_id', 'initialize_id', 'protocol', 'protocol_float',
                     'identity', 'version', 'malformed', 'wrong_error', 'timeout'):
            with self.subTest(mode=mode), patch('crossreview.isolation._confined',
                                                side_effect=lambda *args, **kwargs: peer(mode)) as launch:
                result = preflight(Path(sys.executable), timeout_s=0.25)
                self.assertEqual(result['anonymous_handshake'], 'passed' if mode == 'good' else 'failed')
                self.assertEqual(result['scope'], 'anonymous_diagnostic')
                self.assertNotIn('release_blocked', result)
                self.assertNotIn('SECRET', json.dumps(result))
                self.assertEqual(launch.call_args.args[0], Path(sys.executable).resolve())
                if mode == 'good':
                    self.assertEqual(result['cli_version'], '1.5.30')
                    self.assertNotIn('isolated_sign_in', result['unchecked'])
                    self.assertTrue({'session_configuration',
                                     'tool_permissions', 'runtime_model', 'effective_credit_policy'}
                                    <= set(result['unchecked']))

    def test_teardown_timeout_sanitized(self):
        @contextmanager
        def timed_out(*args, **kwargs):
            with peer('good') as child:
                yield child
            raise subprocess.TimeoutExpired(['/private/SECRET'], 2)

        with patch('crossreview.isolation._confined', side_effect=timed_out):
            result = preflight(Path(sys.executable))
        self.assertEqual(result['anonymous_handshake'], 'failed')
        self.assertEqual(result['reason'], 'preflight_failed')
        self.assertEqual(result['scope'], 'anonymous_diagnostic')
        self.assertNotIn('SECRET', json.dumps(result))

    def test_missing_prerequisites(self):
        with patch('crossreview.isolation._confined', side_effect=Blocked('bubblewrap_unavailable')) as launch:
            self.assertEqual(preflight(Path('relative'))['anonymous_handshake'], 'failed')
            launch.assert_not_called()
            self.assertEqual(preflight(Path(sys.executable))['anonymous_handshake'], 'failed')
            launch.assert_called_once()
