"""Anonymous doctor diagnostics using synthetic installations and ACP peers."""
from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked, Host
from crossreview.isolation import _confined, confinement_status
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case
from tests.fakes import Provider
from tests.repos import make_repo
from tests.test_provider_preflight import peer

WRAPPER = b'#!/bin/sh\nexport AGY_CLI_DISABLE_AUTO_UPDATE=1\nexec /usr/lib/antigravity-cli/agy "$@"\n'


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = Host(make_repo(self.home / 'repo'), 'one', 'main', False)
        self.service = Service(Store(self.home / 'private/state'))
        self.cli = self.home / '.local/bin/agy'
        self.cli.parent.mkdir(parents=True)
        shutil.copy(sys.executable, self.cli)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=str(self.cli.parent)))
        self.isolation = self.enterContext(patch('crossreview.isolation.confinement_status', return_value='ready'))
        self.launch = self.enterContext(patch('crossreview.isolation._confined',
                                              side_effect=lambda *a, **kw: peer('doctor')))

    def doctor(self):
        return self.service.manage(self.host, 'doctor', self.fail)

    def assert_unknown(self, state):
        result = self.doctor()
        self.assertIsNone(result['version'])
        self.assertEqual(result.get('version_check', {}).get('state'), state)
        self.assertNotIn('SECRET', repr(result))
        summary = result.get('readiness', {}).get('summary', '').lower()
        if state == 'failed':
            self.assertIn('version check failed', summary)
        elif state == 'unsupported':
            self.assertIn('unsupported installation', summary)
        elif result['cli']:
            self.assertIn('sandbox', summary)
        else:
            self.assertEqual(result['reasons'], ('provider_unavailable',))
            self.assertIn('agy', summary)
            self.assertIn('unavailable', summary)
        if result['cli']:
            self.assertIn('version_unverified', result['reasons'])

    def assert_preview(self, result):
        self.assertEqual(result.get('mode'), 'personal')
        self.assertEqual(result['model'], 'gemini-4-neon-high')
        self.assertIsNone(result['session_model'])
        self.assertEqual(result['readiness']['state'], 'blocked')
        summary = result['readiness']['summary'].lower()
        for word in ('preview', 'live', 'delegation', 'local', 'quota', 'signing in',
                     'signed-in', 'current cli sign-in', 'paid fallback off', 'charges', 'requested model'):
            self.assertIn(word, summary)
        self.assertLess(len(summary), 500)

    def test_only_doctor_initializes_and_never_grants(self):
        status = self.service.manage(self.host, 'status', self.fail)
        self.assertEqual(status['grant'], 'missing')
        self.assertEqual(status['reasons'], ('personal_runtime_unvalidated', 'version_unverified',
                                             'provider_sign_in_isolation_unverified'))
        self.assert_preview(status)
        self.service.manage(self.host, 'disable', self.fail)
        status = self.service.manage(self.host, 'status', self.fail)
        injected = Service(self.service.store, Provider()).manage(self.host, 'doctor', self.fail)
        self.assertEqual(injected['version'], '1.0.0')
        self.assertEqual(injected['reasons'], ())
        self.assertEqual(injected.get('readiness', {}).get('state'), 'ready')
        self.launch.assert_not_called()
        result = self.doctor()
        self.assertEqual(result['version'], '1.5.30')
        self.assertEqual(result['version_check']['state'], 'verified')
        self.assert_preview(result)
        self.assertEqual(result['reasons'], tuple(r for r in status['reasons'] if r != 'version_unverified'))
        self.assertEqual(result['quota'], dict(state='not_checked'))
        package, binary, args, *_ = self.launch.call_args.args
        self.assertEqual((package.files, package.prompt, binary), ({}, b'', self.cli))
        self.assertIn('acp', args)
        self.assertIn('--disable-telemetry', args)
        self.assertEqual(result['grant'], 'disabled')
        self.assertIsNone(result['account'])
        self.assertIsNone(result['credits_protected'])
        self.assertEqual(self.service.manage(self.host, 'status', self.fail), status)
        with self.assertRaisesRegex(Blocked, 'provider_not_ready'):
            self.service.manage(self.host, 'enable', self.fail)
        job = replace(case('ordinary'), base='HEAD', head=None, target_mode='working', context_paths=())
        (self.host.primary / 'file.txt').write_text('updated')
        self.assertEqual(self.service.execute(self.host, job, self.fail, Event()).route, 'native')
        self.launch.assert_called_once()

    def test_malformed_identity_version_and_timeout_not_cached(self):
        for mode in ('doctor', 'identity', 'version', 'digits', 'length', 'protocol_float',
                     'initialize_id', 'malformed', 'timeout'):
            with self.subTest(mode=mode):
                self.launch.side_effect = lambda *a, **kw: peer(mode)
                start = time.monotonic()
                if mode == 'doctor':
                    self.assertEqual(self.doctor()['version'], '1.5.30')
                else:
                    self.assert_unknown('failed')
                self.assertLess(time.monotonic() - start, 5)

    def test_launch_and_teardown_failure(self):
        @contextmanager
        def teardown_failure(*args, **kwargs):
            with peer('doctor') as child:
                yield child
            raise subprocess.TimeoutExpired(['SECRET'], 1)

        for failure in (OSError('SECRET'), teardown_failure):
            self.launch.side_effect = failure
            self.assert_unknown('failed')

    def test_unavailable_cli_or_isolation(self):
        self.isolation.return_value = 'namespace_unavailable'
        self.assert_unknown('unavailable')
        self.isolation.return_value = 'ready'
        self.cli.unlink()
        self.assert_unknown('unavailable')
        self.launch.assert_not_called()

    def test_one_namespace_check_per_doctor(self):
        def launch(command, root):
            child = self.enterContext(peer('doctor'))
            child.shutdown = child.stdin.close
            return child

        self.launch.side_effect = _confined
        self.isolation.side_effect = ['ready', 'namespace_unavailable']
        with patch('crossreview.isolation._start', side_effect=launch) as start:
            self.assertEqual(self.doctor()['version'], '1.5.30')
            self.assertEqual(self.doctor()['version_check'],
                             dict(state='unavailable', reason='namespace_unavailable'))
            start.assert_called_once()

    def test_untrusted_or_ambiguous_cli(self):
        shadow = self.host.primary / 'agy'
        shutil.copy(self.cli, shadow)
        with patch.dict(os.environ, PATH=f'{shadow.parent}:{self.cli.parent}'):
            self.assert_unknown('unsupported')
        self.cli.unlink()
        self.cli.symlink_to(shadow)
        self.assert_unknown('unsupported')
        self.cli.unlink()
        self.cli.write_bytes(WRAPPER)
        self.cli.chmod(0o700)
        self.assert_unknown('unsupported')
        shutil.copy(shadow, self.cli)
        (self.cli.parent / '.git').touch()
        self.assert_unknown('unsupported')
        self.launch.assert_not_called()

    def test_exact_system_wrapper_only_binds_native_target(self):
        target = self.home / 'lib/antigravity-cli/agy'
        target.parent.mkdir(parents=True)
        shutil.copy(self.cli, target)
        self.enterContext(patch('crossreview.provider._SYSTEM_CLI', self.cli, create=True))
        self.enterContext(patch('crossreview.provider._NATIVE_CLI', target, create=True))
        self.cli.write_bytes(WRAPPER + b'# extra')
        self.assert_unknown('unsupported')
        self.launch.assert_not_called()
        self.cli.write_bytes(WRAPPER)
        self.assertEqual(self.doctor()['version'], '1.5.30')
        self.assertEqual(self.launch.call_args.args[1], target)
        target.write_bytes(WRAPPER)
        self.assert_unknown('unsupported')
        target.unlink()
        target.symlink_to(sys.executable)
        self.assert_unknown('unsupported')
        self.launch.assert_called_once()

    def test_bubblewrap_shadow_and_staging_failure(self):
        shadow = self.cli.with_name('bwrap')
        shutil.copy(sys.executable, shadow)
        with patch('crossreview.isolation._start', side_effect=OSError('SECRET')) as start:
            self.assertEqual(confinement_status(), 'bubblewrap_unavailable')
            start.assert_not_called()
        with patch.dict(os.environ, PATH='/usr/bin'), patch('crossreview.isolation._staging', side_effect=OSError('SECRET')):
            self.assertNotEqual(confinement_status(), 'ready')
