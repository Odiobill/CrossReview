"""Synthetic local CLI and native environment, with no external service."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from crossreview import acp, isolation
from crossreview.contracts import Blocked
from crossreview.provider import personal_destination


class SyntheticRuntime(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cli = self.home / '.local/bin/agy'
        self.cli.parent.mkdir(parents=True)
        shutil.copy('/usr/bin/python3', self.cli)
        self.profile = self.home / '.gemini/antigravity-cli'
        self.profile.mkdir(mode=0o700, parents=True)
        (self.profile / 'history').write_text('synthetic private data')
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=f'{self.cli.parent}:/usr/bin',
                                     AGY_CLI_DISABLE_AUTO_UPDATE='0', PROFILE_MARKER='synthetic'))
        self.dest = personal_destination()

    def candidate(self):
        return acp.PersonalProvider(isolation._PersonalRuntime(self.cli))

    @contextmanager
    def peer(self, code):
        # Allow this synthetic Python script in place of the installed ELF.
        self.cli.write_text('#!/usr/bin/python3 -I\n' + code)
        with patch.object(isolation, 'diagnostic_binary', return_value=self.cli):
            yield self.candidate()


class PersonalRuntimeTests(SyntheticRuntime):
    def test_native_arguments_leave_hooks_and_permissions_to_the_cli(self):
        args = isolation._provider_arguments()
        self.assertEqual(args[2:], ['--model', 'gemini-4-neon-high', 'acp'])
        self.assertEqual(args[0], '--settings')
        self.assertEqual(json.loads(args[1]), {'useG1Credits': False})

    def test_native_command_and_environment_without_diagnostics(self):
        root = self.home / 'selected project'
        root.mkdir()
        (root / '.gitignore').write_text('ignored\n')
        (root / 'ignored').write_text('local only')
        code = """
import json, os, sys
from pathlib import Path
profile = Path.home() / '.gemini/antigravity-cli'
(profile / 'cache').write_text('updated')
print(json.dumps([[str(Path(sys.argv[0]).resolve()), *sys.argv[1:]], os.getcwd(), os.getenv('PWD'), os.getenv('PROFILE_MARKER'),
                  os.getenv('AGY_CLI_DISABLE_AUTO_UPDATE'), (profile / 'history').read_text(),
                  Path('ignored').read_text()]), flush=True)
"""
        with (patch.object(isolation, 'confinement_status', return_value='namespace_unavailable'),
              self.peer(code) as provider, provider.launch(root, self.dest, lambda: True) as child):
            argv, cwd, pwd, marker, disable, history, ignored = json.loads(child.stdout.readline())
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(), b'')
            self.assertEqual(child.root, root)
            self.assertEqual((cwd, pwd), (str(root), str(root)))
            self.assertEqual(argv[:2], [str(self.cli), '--settings'])
            self.assertEqual(json.loads(argv[2]), {'useG1Credits': False})
            self.assertEqual(argv[3:], ['--model', 'gemini-4-neon-high', 'acp'])
            self.assertEqual((marker, disable, history, ignored),
                             ('synthetic', '1', 'synthetic private data', 'local only'))
        self.assertEqual((self.profile / 'cache').read_text(), 'updated')
        self.assertEqual(os.environ['AGY_CLI_DISABLE_AUTO_UPDATE'], '0')

    def test_native_cli_exit_is_observable_before_shutdown(self):
        with (self.peer('raise SystemExit(7)') as provider,
              provider.launch(self.home, self.dest, lambda: True) as child):
            fd = os.pidfd_open(child.process.pid)
            self.addCleanup(os.close, fd)
            self.assertTrue(select.select([fd], [], [], 2)[0], 'session still running after CLI exit')
            self.assertEqual(child.exit_status, 7)

    def test_controller_death_stops_nonreading_cli_and_descendant(self):
        self.cli.write_text("""#!/usr/bin/python3 -I
import os, signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = os.fork()
if child:
    print(os.getpid(), child, flush=True)
time.sleep(30)
""")
        controller = """
from pathlib import Path
import signal
from crossreview import acp, isolation
from crossreview.provider import personal_destination
cli = Path.home() / '.local/bin/agy'
isolation.diagnostic_binary = lambda _: cli
provider = acp.PersonalProvider(isolation._PersonalRuntime(cli))
with provider.launch(Path.home(), personal_destination(), lambda: True) as session:
    print(session.stdout.readline().decode(), flush=True)
    signal.pause()
"""
        with subprocess.Popen([sys.executable, '-B', '-c', controller], stdout=subprocess.PIPE) as owner:
            fds = []
            try:
                self.assertTrue(select.select([owner.stdout], [], [], 5)[0])
                pids = list(map(int, owner.stdout.readline().split()))
                self.assertEqual(len(pids), 2)
                self.assertEqual(os.getpgid(pids[1]), pids[0])
                for pid in pids:
                    fds.append(os.pidfd_open(pid))
                owner.kill()
                owner.wait(timeout=2)
                for fd, name in zip(fds, ('CLI', 'descendant')):
                    self.assertTrue(select.select([fd], [], [], 3)[0], f'{name} survived controller death')
            finally:
                owner.kill()
                for fd in fds:
                    try:
                        signal.pidfd_send_signal(fd, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    os.close(fd)

    def test_untrusted_or_changed_binary_blocks_launch(self):
        self.assertIn('personal_runtime_unvalidated', acp.PersonalProvider().inspect_provider().reasons)
        self.assertEqual(self.candidate().inspect_provider().reasons, ())
        for mutation in ('writable', 'symlink', 'alias', 'replaced'):
            with self.subTest(mutation=mutation):
                provider = self.candidate()
                other = self.home / mutation
                if mutation == 'writable':
                    self.cli.chmod(0o777)
                elif mutation == 'symlink':
                    self.cli.rename(other)
                    self.cli.symlink_to(other)
                elif mutation == 'alias':
                    other.hardlink_to(self.cli)
                else:
                    self.cli.rename(other)
                    shutil.copy(other, self.cli)
                self.assertTrue(provider.inspect_provider().reasons)
                with self.assertRaises(Blocked):
                    with provider.launch(self.home, self.dest, self.fail):
                        self.fail('unexpected launch')
                self.cli.unlink()
                shutil.copy('/usr/bin/python3', self.cli)

    def test_installation_change_during_authorization_is_unsent(self):
        disclosed = []
        def change():
            self.cli.rename(self.home / 'old')
            shutil.copy('/usr/bin/python3', self.cli)
            return True

        authorization = isolation.LaunchAuthorization(change, lambda: True, lambda: disclosed.append(True))
        with self.assertRaises(Blocked):
            with self.candidate().launch(self.home, self.dest, authorization):
                self.fail('unexpected launch')
        self.assertFalse(disclosed)

    def test_replacement_during_final_grant_check_cannot_change_executable(self):
        def replace_binary():
            self.cli.rename(self.home / 'pinned')
            shutil.copy('/usr/bin/false', self.cli)
            return True

        authorization = isolation.LaunchAuthorization(lambda: True, replace_binary)
        with (self.peer("print('original', flush=True)") as provider,
              provider.launch(self.home, self.dest, authorization) as child):
            self.assertEqual(child.stdout.readline(), b'original\n')

    def test_authorization_and_installation_rechecked_before_launch(self):
        def replace_binary():
            self.cli.rename(self.home / 'old')
            shutil.copy('/usr/bin/python3', self.cli)
            return True

        for authorize in (lambda: False, replace_binary):
            with self.subTest(authorize=authorize), self.assertRaises(Blocked):
                with self.candidate().launch(self.home, self.dest, authorize):
                    self.fail('unexpected launch')
