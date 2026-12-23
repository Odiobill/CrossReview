from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.isolation import (ConfinementCheck, _command, _confined, _provider_arguments,
                                   _start, confinement_status, sandbox)
from crossreview.provider import Destination, settings
from crossreview.screen import Package, _hash, _json


def package(name='rates.py', *, files=None):
    if files is None:
        files = {name: b'rate = 12\n'}
    manifest = {'files': {name: _hash(data) for name, data in files.items()}, 'excluded': {}}
    prompt, diff = b'{}', _hash(b'')
    return Package(prompt, files, _hash(_json({'prompt': _hash(prompt), 'manifest': manifest, 'diff': diff})), diff, manifest)


@contextmanager
def offline_probe(package, fixture):
    with tempfile.TemporaryDirectory(prefix='crossreview-private-') as name:
        marker = Path(name) / 'private-marker'
        marker.write_text('synthetic private data')
        with _confined(package, Path('/usr/bin/python3').resolve(), ['-I', '-B', '/probe.py', str(marker)],
                       authorized=lambda: True, readonly_mounts=((fixture, '/probe.py'),)) as child:
            yield child


class IsolationTests(unittest.TestCase):
    def test_read_only_view(self):
        status = confinement_status()
        if status != 'ready':
            with self.assertRaises(Blocked) as exc:
                with offline_probe(package(), Path(__file__).parent / "fixtures" / "view_probe.py"):
                    self.fail('unexpected launch')
            self.assertEqual(exc.exception.code, status)
            self.skipTest(status)
        with offline_probe(package(), Path(__file__).parent / "fixtures" / "view_probe.py") as child:
            self.assertEqual(child.root, Path("/project"))
            staging = child.staging
            probe = json.loads(child.stdout.readline())
            self.assertEqual(probe['project_files'], ['rates.py'])
            self.assertFalse(probe['can_write'] or probe['can_read_private'])
            self.assertFalse(probe['settings_write'] or probe['git_visible'])
            self.assertTrue(probe['scratch_write'])
        self.assertFalse(staging.exists())
        with self.assertRaises(RuntimeError):
            with offline_probe(package(), Path(__file__).parent / 'fixtures' / 'view_probe.py') as child:
                staging = child.staging
                raise RuntimeError('cancel')
        self.assertFalse(staging.exists())

    def test_official_command(self):
        arguments = _provider_arguments()
        command = _command('/usr/bin/bwrap', Path('/tmp/synthetic'), Path('/opt/agy'), arguments)
        self.assertEqual(command[-len(arguments):], arguments)
        self.assertEqual(json.loads(arguments[1]), settings())
        self.assertEqual(arguments[2:], ['--model', 'gemini-4-neon-high', 'acp', '--sandbox', '--disable-telemetry',
                                         '--include-default-customizations=false'])
        self.assertIn('--unshare-all', command)
        self.assertNotIn('--share-net', command)
        self.assertIn('/project', command)
        self.assertIn('/opt/agy', command)
        bind_sources = [Path(command[index + 1]) for index, option in enumerate(command)
                        if option in ('--bind', '--ro-bind', '--dev-bind')]
        for source in bind_sources:
            self.assertFalse(source.is_relative_to(Path.home()))

    def test_stderr_thread_failure_reaps_spawned_child(self):
        children = []
        popen = subprocess.Popen

        def spawn(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            return child

        try:
            with (patch('subprocess.Popen', spawn),
                  patch('threading.Thread.start', side_effect=RuntimeError('cannot start thread')),
                  self.assertRaises((Blocked, RuntimeError))):
                _start(['/usr/bin/sleep', '60'], Path('/tmp'))
            child, = children
            self.assertIsNotNone(child.returncode)
            self.assertTrue(all(pipe.closed for pipe in (child.stdin, child.stdout, child.stderr)))
        finally:
            for child in children:
                with child:
                    child.kill()

    def test_descendant_shutdown(self):
        with tempfile.TemporaryDirectory() as name:
            session = _start([sys.executable, '-I', '-c',
                              'import subprocess,sys; p=subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); print(p.pid, flush=True)'], Path(name))
            pid = int(session.stdout.readline())
            session.process.wait(timeout=2)
            session.shutdown()
            for _ in range(50):
                try:
                    state = Path(f'/proc/{pid}/stat').read_text().split(') ')[1][0]
                except (FileNotFoundError, ProcessLookupError):
                    break
                if state == 'Z':
                    break
                time.sleep(0.02)
            else:
                self.fail('descendant remained alive')

    def test_missing_bubblewrap(self):
        with patch('crossreview.isolation.shutil.which', return_value=None):
            self.assertEqual(confinement_status(), 'bubblewrap_unavailable')
            with self.assertRaisesRegex(Blocked, 'bubblewrap_unavailable'):
                with offline_probe(package(), Path(__file__).parent / "fixtures" / "view_probe.py"):
                    pass

    def test_confined_rejects_unchecked_or_used_probe(self):
        with patch('crossreview.isolation.confinement_status', return_value='ready'):
            used = ConfinementCheck()
            used.consume()
        with patch('crossreview.isolation._start') as start:
            for check in ('ready', SimpleNamespace(status='ready', consume=lambda: None), used):
                with self.subTest(check=check), self.assertRaises(Blocked):
                    with _confined(package(), Path('/synthetic'), [], lambda: True, check=check):
                        self.fail('unexpected launch')
            start.assert_not_called()

    def test_live_launch_is_blocked(self):
        with self.assertRaisesRegex(Blocked, 'provider_not_ready'):
            with sandbox(package(), Destination('antigravity', 'synthetic', 'gemini-4-neon-high'), lambda: True):
                self.fail('unexpected live launch')
        destination = Destination('antigravity', 'synthetic', 'gemini-4-neon-high')
        with patch('crossreview.isolation.require_ready', return_value=destination), \
             patch('crossreview.isolation._start') as start:
            with self.assertRaisesRegex(Blocked, 'provider_sign_in_isolation_unverified'):
                with sandbox(package(), destination, lambda: True):
                    self.fail('unexpected live launch')
            start.assert_not_called()
