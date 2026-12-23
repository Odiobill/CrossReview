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
from crossreview.acp import PersonalProvider
from crossreview.isolation import ConfinementCheck, _confined, _start, confinement_status
from crossreview.provider import personal_destination


@contextmanager
def offline_probe():
    with tempfile.TemporaryDirectory() as name:
        marker = Path(name) / 'private-marker'
        marker.write_text('synthetic private data')
        fixture = Path(__file__).parent / 'fixtures/view_probe.py'
        with _confined(Path('/usr/bin/python3').resolve(), ['-IB', '-c', fixture.read_text(), str(marker)]) as child:
            yield child


class IsolationTests(unittest.TestCase):
    def test_empty_offline_diagnostic(self):
        status = confinement_status()
        if status != 'ready':
            with self.assertRaises(Blocked) as exc:
                with offline_probe():
                    self.fail('unexpected launch')
            self.assertEqual(exc.exception.code, status)
            self.skipTest(status)
        with offline_probe() as child:
            self.assertEqual(child.root, Path('/project'))
            probe = json.loads(child.stdout.readline())
            self.assertEqual(probe['project_files'], [])
            self.assertFalse(probe['can_write'] or probe['can_read_private'])
            self.assertFalse(probe['git_visible'] or probe['network'])
            self.assertTrue(probe['scratch_write'])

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
                with offline_probe():
                    pass

    def test_confined_rejects_unchecked_or_used_probe(self):
        with patch('crossreview.isolation.confinement_status', return_value='ready'):
            used = ConfinementCheck()
            used.consume()
        with patch('crossreview.isolation._start') as start:
            for check in ('ready', SimpleNamespace(status='ready', consume=lambda: None), used):
                with self.subTest(check=check), self.assertRaises(Blocked):
                    with _confined(Path('/synthetic'), [], check=check):
                        self.fail('unexpected launch')
            start.assert_not_called()

    def test_missing_cli_blocks_launch(self):
        with patch('shutil.which', return_value=None), self.assertRaisesRegex(Blocked, 'provider_not_ready'):
            with PersonalProvider().launch(Path.cwd(), personal_destination(), self.fail):
                self.fail('unexpected live launch')
