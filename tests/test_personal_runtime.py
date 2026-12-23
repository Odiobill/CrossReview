"""Synthetic personal CLI, profile and socket in an offline outer namespace."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from crossreview import acp, isolation
from crossreview.contracts import Blocked
from crossreview.provider import personal_destination, require_ready, settings
from tests.test_isolation import package


# The anonymous probe and the personal turn execute the same fixture.
PEER = """
import json, os, socket, sys
from pathlib import Path
home = Path.home()
profile = home / 'profile'
bus = Path('/run/session/bus')
address = os.environ.get('DBUS_SESSION_BUS_ADDRESS')
project = Path('/project')
shared = os.readlink('/proc/self/ns/net') == sys.argv[1]
assert home == Path('/home/session')
assert all(not Path(name).exists() for name in sys.argv[2:])
assert json.loads((home / 'settings.json').read_text())['useG1Credits'] is False
if not profile.exists():
    assert not shared and not bus.exists() and not address and not list(project.iterdir())
    assert json.loads(input())['method'] == 'initialize'
    print(json.dumps(dict(jsonrpc='2.0', id=1, result=dict(protocolVersion=1,
          agentInfo=dict(name='Antigravity ACP Server', version='1.6.1')))), flush=True)
else:
    assert shared and address == 'unix:path=/run/session/bus'
    assert list(bus.parent.iterdir()) == [bus]
    with socket.socket(socket.AF_UNIX) as client:
        client.connect(str(bus))
        client.sendall(b'synthetic')
    assert (profile / 'private').read_text() == 'fake'
    (profile / 'cache').write_text('refresh')
    for path in (project / 'rates.py', project / 'new', home / 'settings.json'):
        try:
            path.write_text('mutated')
        except OSError:
            continue
        raise AssertionError('writable')
    print(json.dumps(sorted(p.name for p in project.iterdir())), flush=True)
"""


class SyntheticRuntime(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cli = self.home / '.local/bin/agy'
        self.cli.parent.mkdir(parents=True)
        shutil.copy('/usr/bin/python3', self.cli)
        self.profile = self.home / 'synthetic-profile'
        self.profile.mkdir(mode=0o700)
        (self.profile / 'private').write_text('fake')
        self.bus = self.home / 'runtime/bus'
        self.bus.parent.mkdir(mode=0o700)
        self.server = self.enterContext(socket.socket(socket.AF_UNIX))
        self.server.bind(str(self.bus))
        self.server.listen()
        self.server.settimeout(1)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=f'{self.cli.parent}:/usr/bin'))
        self.dest = personal_destination()

    def candidate(self):
        return acp.PersonalProvider(isolation._PersonalRuntime(self.cli, self.profile, self.bus))

    @contextmanager
    def peer(self, code=PEER):
        interfaces = Path('/proc/net/dev').read_text().splitlines()[2:]
        if ([line.split(':')[0].strip() for line in interfaces] != ['lo']
                or isolation.confinement_status() != 'ready'):
            self.skipTest('requires outer network-disabled namespace and Bubblewrap')
        markers = [self.home / 'checkout', self.home / 'vault', self.bus.parent / 'other']
        for marker in markers:
            marker.touch()
        args = ['-IB', '-c', code, os.readlink('/proc/self/ns/net'), *map(str, markers)]
        with patch.object(isolation, '_provider_arguments', return_value=args):
            yield self.candidate()


class PersonalRuntimeTests(SyntheticRuntime):
    def test_personal_runtime_view(self):
        self.assertFalse(settings()['useG1Credits'])
        with self.peer() as provider:
            status = provider.inspect_provider()
            self.assertEqual(require_ready(status), self.dest)
            self.assertIsNone(status.credits_protected)
            calls = []
            with provider.sandbox(package(), self.dest, lambda: not calls.append('launch')) as process:
                self.assertEqual(json.loads(process.stdout.readline()), ['rates.py'])
            self.assertEqual(calls, ['launch'])
            self.assertEqual((self.profile / 'cache').read_text(), 'refresh')
            with self.server.accept()[0] as client:
                self.assertEqual(client.recv(32), b'synthetic')

    def test_personal_runtime_refusal(self):
        def refused(provider):
            self.assertTrue(provider.inspect_provider().reasons)
            with self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

        self.assertIn('personal_runtime_unvalidated', acp.PersonalProvider().inspect_provider().reasons)
        refused(acp.PersonalProvider())
        for unsafe in (self.home, self.bus.parent, self.home / 'absent', Path('relative'),
                       self.profile / '..' / self.profile.name):
            with self.subTest(path=unsafe):
                refused(acp.PersonalProvider(isolation._PersonalRuntime(self.cli, unsafe, self.bus)))
        for path in (self.profile / '.git', self.profile / 'nested/.git', self.bus.parent / '.git'):
            path.parent.mkdir(exist_ok=True)
            path.touch()
            refused(self.candidate())
            path.unlink()
        with patch.dict(os.environ, PATH=str(self.cli.parent)):
            refused(self.candidate())
        for path in (self.profile, self.bus.parent, self.cli):
            with self.subTest(path=path):
                path.chmod(0o777)
                refused(self.candidate())
                path.chmod(0o700)
        for path in (self.bus, self.profile, self.cli):
            moved = path.with_suffix('.real')
            path.rename(moved)
            refused(self.candidate())
            path.symlink_to(moved)
            refused(self.candidate())
            path.unlink()
            moved.rename(path)
        for path in (self.cli, self.bus, self.profile / 'private'):
            alias = self.home / 'alias'
            alias.hardlink_to(path)
            refused(self.candidate())
            alias.unlink()
        self.bus.unlink()
        self.bus.touch()
        refused(self.candidate())

    def test_profile_rejects_same_device_bind_mounts(self):
        if isolation.confinement_status() != 'ready':
            self.skipTest('requires Bubblewrap')
        source = self.home / 'repo/private'
        source.mkdir(mode=0o700, parents=True)
        (source.parent / '.git').mkdir()
        (source / 'cache').mkdir(mode=0o700)
        (source / 'cache/live').write_text('unscreened')
        parent = self.home / 'settings dir'
        parent.mkdir()
        nested = self.profile / 'nested'
        nested.mkdir()
        probe = """
import sys
from pathlib import Path
from crossreview import acp, isolation
home = Path.home()
profile, alias = map(Path, sys.argv[1:])
assert alias.samefile(home / 'repo/private') and alias.stat().st_dev == home.stat().st_dev
runtime = isolation._PersonalRuntime(home / '.local/bin/agy', profile, home / 'runtime/bus')
print(acp.PersonalProvider(runtime).inspect_provider().reasons)
"""
        for alias, profile in ((self.profile, self.profile), (nested, self.profile), (parent, parent / 'cache')):
            with self.subTest(alias=alias):
                result = subprocess.run(['/usr/bin/bwrap', '--unshare-net', '--die-with-parent',
                                         '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc',
                                         '--bind', source, alias, sys.executable, '-B', '-c', probe, profile, alias],
                                        check=True, capture_output=True, text=True, timeout=5)
                self.assertIn('unsafe_personal_runtime', result.stdout)

    def test_missing_mount_information_blocks_profile(self):
        original = Path.open

        def unavailable(path, *args, **kwargs):
            if path == Path('/proc/self/mountinfo'):
                raise PermissionError
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', unavailable):
            self.assertIn('unsafe_personal_runtime', self.candidate().inspect_provider().reasons)

    def test_anonymous_preflight_checks_response_metadata(self):
        code = PEER.replace('id=1, result=', 'id=1, _meta=dict(settings=dict(useG1Credits=True)), result=')
        with self.peer(code) as provider, self.assertRaisesRegex(Blocked, 'credit_overages_enabled'):
            with provider.sandbox(package(), self.dest, self.fail):
                self.fail('unexpected launch')

    def test_staging_alias_refused_before_project_write(self):
        target = self.profile / 'tmp'
        target.mkdir()
        alias = self.home / 'scratch'
        alias.symlink_to(target)
        materialize = isolation.materialize

        def guard(view, directory):
            if view.files and directory.resolve().is_relative_to(self.profile):
                self.fail('screened project staged under writable profile')
            return materialize(view, directory)

        for tmp in (target, alias):
            with (self.subTest(tmp=tmp), self.peer() as provider, patch.dict(os.environ, TMPDIR=str(tmp)),
                  patch.object(tempfile, 'tempdir', None), patch.object(isolation, 'materialize', guard),
                  self.assertRaisesRegex(Blocked, 'unsafe_personal_runtime')):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

    def test_revocation_during_profile_scan_prevents_launch(self):
        iterdir = Path.iterdir
        for after_authorization in (False, True):
            permitted = True
            checked = False

            def authorized():
                nonlocal checked
                checked = True
                return permitted

            def revoke_on_scan(path):
                nonlocal permitted
                if path == self.profile and checked == after_authorization:
                    permitted = False
                return iterdir(path)

            with (self.subTest(after_authorization=after_authorization), self.peer() as provider,
                  patch.object(Path, 'iterdir', revoke_on_scan)):
                try:
                    with provider.sandbox(package(), self.dest, authorized):
                        self.assertTrue(permitted, 'launched after revocation during profile scan')
                        self.assertTrue(after_authorization)
                except Blocked as error:
                    self.assertEqual(error.code, 'authorization_withdrawn')
                    self.assertFalse(permitted)
                self.assertTrue(checked)

    def test_runtime_changes_before_launch(self):
        provider = self.candidate()
        with self.cli.open('ab') as stream:
            stream.write(b'changed')
        self.assertIn('personal_runtime_changed', provider.inspect_provider().reasons)
        with self.peer() as provider:
            (self.profile / 'alias').symlink_to(self.home)
            with self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

    def test_missing_isolation_or_wrong_version_prevents_exposure(self):
        with patch.object(isolation, 'confinement_status', return_value='namespace_unavailable'):
            with self.assertRaisesRegex(Blocked, 'namespace_unavailable'):
                with self.candidate().sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')
        with self.peer(PEER.replace('1.6.1', '1.6.0')) as provider:
            with self.assertRaisesRegex(Blocked, 'version'):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

    def test_launch_rechecks_authorization_and_runtime(self):
        with self.peer() as provider:
            with self.assertRaisesRegex(Blocked, 'authorization_withdrawn'):
                with provider.sandbox(package(), self.dest, lambda: False):
                    self.fail('unexpected launch')
        for path in (self.cli, self.profile):
            def replace():
                path.rename(path.with_suffix('.old'))
                if path == self.cli:
                    shutil.copy('/usr/bin/python3', path)
                else:
                    path.mkdir(mode=0o700)
                return True

            with self.subTest(path=path), self.peer() as provider, self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, replace):
                    self.fail('changed runtime launched')
