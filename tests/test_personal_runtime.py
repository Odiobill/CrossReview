"""Synthetic personal CLI, profile and socket in an offline outer namespace."""

from contextlib import contextmanager
import errno
import fcntl
import json
import os
from pathlib import Path
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from crossreview import acp, isolation
from crossreview.contracts import Blocked
from crossreview.provider import personal_destination, require_ready, settings
from tests.test_isolation import package


# The anonymous probe and the personal turn execute the same fixture.
PEER = r"""
import json, os, socket, sys
from pathlib import Path
home = Path.home()
profile = home / '.gemini/antigravity-cli'
assert not (home / 'profile').exists()
bus = Path('/run/session/bus')
address = os.environ.get('DBUS_SESSION_BUS_ADDRESS')
project = Path('/project')
shared = os.readlink('/proc/self/ns/net') == sys.argv[1]
assert home == Path('/home/session')
assert all(not Path(name).exists() for name in sys.argv[2:])
assert json.loads((home / 'settings.json').read_text())['useG1Credits'] is False
files = {
    Path('/etc/hosts'): '127.0.0.1 localhost\n::1 localhost\n',
    Path('/etc/resolv.conf'): 'nameserver 192.0.2.1\n',
    Path('/etc/ssl/cert.pem'): 'test CA',
    Path('/etc/ssl/certs/ca-certificates.crt'): 'test CA',
}
if not profile.exists():
    assert not Path('/etc').exists() and not (home / '.gemini').exists()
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
    assert {p for p in Path('/etc').rglob('*') if not p.is_dir()} == set(files)
    assert all(p.read_text() == expected for p, expected in files.items())
    assert profile.stat().st_mode & 0o777 == 0o700
    assert list(profile.iterdir()) == [profile / 'settings.json']
    assert (profile / 'settings.json').read_bytes() == (home / 'settings.json').read_bytes()
    (profile / 'cache').write_text('refresh')
    (profile / 'alias').symlink_to(sys.argv[2])
    for path in (project / 'rates.py', project / 'new', home / 'settings.json', profile / 'settings.json', *files):
        assert os.statvfs(path if path.exists() else project).f_flag & os.ST_RDONLY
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
        self.profile = self.home / '.gemini/antigravity-cli'
        self.profile.mkdir(mode=0o700, parents=True)
        (self.profile / 'history').write_text('synthetic private data')
        self.etc = self.home / 'etc'
        (self.etc / 'ssl').mkdir(parents=True)
        (self.etc / 'ca-certificates').mkdir()
        self.resolver = self.etc / 'resolv.conf'
        self.resolver.write_text('nameserver 192.0.2.1\n')
        self.bundle = self.etc / 'ca-certificates/test.pem'
        self.bundle.write_text('test CA')
        self.pem = self.etc / 'ssl/cert.pem'
        self.pem.symlink_to(self.bundle)
        self.enterContext(patch.object(isolation, '_ETC', self.etc))
        self.enterContext(patch.object(isolation, '_SYSTEM_UID', os.getuid()))
        self.bus = self.home / 'runtime/bus'
        self.bus.parent.mkdir(mode=0o700)
        self.server = self.enterContext(socket.socket(socket.AF_UNIX))
        self.server.bind(str(self.bus))
        self.server.listen()
        self.server.settimeout(1)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), PATH=f'{self.cli.parent}:/usr/bin'))
        self.dest = personal_destination()

    def candidate(self):
        return acp.PersonalProvider(isolation._PersonalRuntime(self.cli, self.bus))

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
            roots = set()
            for _ in range(2):
                with provider.sandbox(package(), self.dest, lambda: not calls.append('launch')) as process:
                    self.assertEqual(process.stdout.readline().strip(), b'["rates.py"]')
                    roots.add(process.staging)
                    self.assertEqual((process.staging / 'profile/cache').read_text(), 'refresh')
                self.assertFalse(process.staging.exists())
                self.assertTrue((self.home / 'checkout').exists())
                with self.server.accept()[0] as client:
                    self.assertEqual(client.recv(32), b'synthetic')
            self.assertEqual(len(roots), 2)
            self.assertEqual(calls, ['launch', 'launch'] * 2)
            self.assertEqual(list(self.profile.iterdir()), [self.profile / 'history'])

    def test_plain_callback_revoked_during_final_mount_check(self):
        check_mounts = isolation._check_profile_mounts
        decisions = []
        allowed = True

        def authorize():
            decisions.append(allowed)
            return allowed

        def revoke(root=None):
            nonlocal allowed
            check_mounts(root)
            if decisions:
                allowed = False

        with (self.peer() as provider, patch.object(isolation, '_check_profile_mounts', revoke),
              self.assertRaisesRegex(Blocked, 'authorization_withdrawn')):
            with provider.sandbox(package(), self.dest, authorize):
                self.fail('launched despite revocation during final mount check')
        self.assertEqual(decisions, [True, False])

    def test_cancel_removes_private_profile(self):
        with self.peer() as provider, self.assertRaisesRegex(RuntimeError, 'cancel'):
            with provider.sandbox(package(), self.dest, lambda: True) as process:
                self.assertEqual(process.stdout.readline().strip(), b'["rates.py"]')
                (process.staging / 'profile').chmod(0)
                raise RuntimeError('cancel')
        self.assertFalse(process.staging.exists())
        self.assertTrue((self.home / 'checkout').exists())

    def test_cleanup_removes_restricted_profile_and_cache(self):
        target = self.home / 'external'
        target.mkdir()
        (target / 'marker').write_text('preserve')
        target.chmod(0o500)
        self.addCleanup(target.chmod, 0o700)
        for name in ('profile', 'profile/cache/nested'):
            for mode in (0, 0o600):
                with self.subTest(name=name, mode=oct(mode)):
                    with isolation._staging(personal=True) as root:
                        cache = root / 'profile/cache/nested'
                        cache.mkdir(parents=True)
                        (cache / 'marker').touch()
                        (cache / 'alias').symlink_to(target)
                        (root / name).chmod(mode)
                    self.assertFalse(root.exists())
                    self.assertEqual(target.stat().st_mode & 0o777, 0o500)
                    self.assertEqual((target / 'marker').read_text(), 'preserve')

    def test_restricted_cache_cleanup_preserves_original_exception(self):
        failure = ValueError('synthetic failure')
        with self.assertRaises(ValueError) as raised:
            with isolation._staging(personal=True) as root:
                cache = root / 'profile/cache'
                cache.mkdir()
                (cache / 'marker').touch()
                cache.chmod(0)
                (root / 'profile').chmod(0o600)
                raise failure
        self.assertIs(raised.exception, failure)
        self.assertFalse(root.exists())

    def test_system_file_refusals(self):
        def refused():
            self.assertIn('unsafe_personal_runtime', self.candidate().inspect_provider().reasons)

        for path in (self.resolver, self.bundle, self.etc / 'ssl', self.bundle.parent):
            with self.subTest(path=path):
                mode = path.stat().st_mode
                path.chmod(0o777)
                refused()
                path.chmod(mode)
        for path in (self.resolver, self.bundle):
            with self.subTest(path=path):
                old = path.with_suffix('.old')
                path.rename(old)
                refused()
                path.mkdir()
                refused()
                path.rmdir()
                path.touch()
                refused()
                path.unlink()
                path.hardlink_to(old)
                refused()
                path.unlink()
                old.rename(path)
        self.pem.unlink()
        self.pem.symlink_to(self.profile / 'history')
        refused()
        self.pem.unlink()
        self.pem.symlink_to(self.bundle)
        self.resolver.unlink()
        self.resolver.symlink_to(self.bundle)
        refused()

    def test_personal_runtime_refusal(self):
        def refused(provider):
            self.assertTrue(provider.inspect_provider().reasons)
            with self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

        self.assertIn('personal_runtime_unvalidated', acp.PersonalProvider().inspect_provider().reasons)
        refused(acp.PersonalProvider())
        with self.assertRaises(TypeError):
            isolation._PersonalRuntime(self.cli, self.profile, self.bus)
        for unsafe in (self.home, self.bus.parent, self.home / 'absent', Path('relative'),
                       self.bus.parent / '..' / 'runtime/bus'):
            with self.subTest(path=unsafe):
                refused(acp.PersonalProvider(isolation._PersonalRuntime(self.cli, unsafe)))
        git = self.bus.parent / '.git'
        git.touch()
        refused(self.candidate())
        git.unlink()
        with patch.dict(os.environ, PATH=str(self.cli.parent)):
            refused(self.candidate())
        for path in (self.bus.parent, self.cli):
            with self.subTest(path=path):
                path.chmod(0o777)
                refused(self.candidate())
                path.chmod(0o700)
        for path in (self.bus, self.cli):
            moved = path.with_suffix('.real')
            path.rename(moved)
            refused(self.candidate())
            path.symlink_to(moved)
            refused(self.candidate())
            path.unlink()
            moved.rename(path)
        for path in (self.cli, self.bus):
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
        (source / 'test.pem').write_text('unscreened')
        staging = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='settings dir ', dir='/tmp')))
        nested = staging / 'profile'
        nested.mkdir()
        probe = """
import os
import sys
from pathlib import Path
from crossreview import isolation
from crossreview.contracts import Blocked
root, alias = map(Path, sys.argv[1:])
isolation._ETC = Path.home() / 'etc'
isolation._SYSTEM_UID = os.getuid()
assert alias.samefile(Path.home() / 'repo/private') and alias.stat().st_dev == Path.home().stat().st_dev
try:
    isolation._check_profile_mounts(root)
except Blocked as error:
    print(error.code)
"""
        for alias, root in ((staging, staging), (nested, staging), (staging, staging / 'cache'),
                            (self.bundle.parent, staging)):
            with self.subTest(alias=alias):
                result = subprocess.run(['/usr/bin/bwrap', '--unshare-net', '--die-with-parent',
                                         '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc',
                                         '--bind', source, alias, sys.executable, '-B', '-c', probe, root, alias],
                                        check=True, capture_output=True, text=True, timeout=5)
                self.assertIn('unsafe_personal_runtime', result.stdout)

    def test_rejected_writable_mount_survives_cleanup(self):
        if isolation.confinement_status() != 'ready':
            self.skipTest('requires Bubblewrap')
        source = self.home / 'synthetic'
        source.mkdir()
        marker = source / 'marker'
        marker.write_text('preserve')
        root = Path('/tmp/crossreview-isolated')
        probe = """
import gc, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from crossreview import isolation
from crossreview.contracts import Blocked
root = Path(sys.argv[1])
with patch.object(tempfile, 'mkdtemp', return_value=str(root)):
    try:
        with isolation._staging(personal=True) as staged:
            print('staged')
            (staged / 'nested').chmod(int(sys.argv[2]))
            isolation._check_profile_mounts(staged)
    except Blocked as error:
        print(error.code)
gc.collect()
"""
        for mode in (0o700, 0):
            with self.subTest(mode=oct(mode)):
                result = subprocess.run(['/usr/bin/bwrap', '--unshare-net', '--die-with-parent',
                                         '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc',
                                         '--tmpfs', '/tmp', '--perms', '0700', '--dir', root,
                                         '--bind', source, root / 'nested', sys.executable, '-B', '-c',
                                         probe, root, str(mode)], capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), ['staged', 'unsafe_personal_runtime'])
                self.assertEqual(source.stat().st_mode & 0o777, mode)
                source.chmod(0o700)
                self.assertEqual(marker.read_text(), 'preserve')

    def test_profile_creation_collision_preserves_existing_directory(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as root:
            profile = Path(root) / 'profile'
            profile.mkdir()
            marker = profile / 'marker'
            marker.touch()
            with patch.object(tempfile, 'mkdtemp', return_value=root), self.assertRaises(Blocked):
                with isolation._staging(personal=True):
                    self.fail('unexpected staging')
            self.assertTrue(marker.exists())

    def test_cleanup_refuses_replaced_staging_directories(self):
        for name in ('', 'profile'):
            with self.subTest(name=name), self.peer() as provider, self.track_staging() as roots:
                def replace():
                    target = roots[0] / name
                    saved = roots[0].with_suffix('.saved')
                    target.rename(saved)
                    self.addCleanup(shutil.rmtree, saved, ignore_errors=True)
                    target.mkdir(mode=0o700)
                    (target / 'marker').write_text('preserve')
                    target.chmod(0o500)
                    return False

                with self.assertRaises(Blocked):
                    with provider.sandbox(package(), self.dest, replace):
                        self.fail('unexpected launch')
                self.addCleanup(shutil.rmtree, roots[0], ignore_errors=True)
                target = roots[0] / name
                self.addCleanup(target.chmod, 0o700)
                self.assertEqual(target.stat().st_mode & 0o777, 0o500)
                self.assertEqual((target / 'marker').read_text(), 'preserve')

    def test_cleanup_refuses_missing_profile_or_file_replacement(self):
        for replacement in ('missing', 'file'):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                saved = Path(tmp) / 'saved'
                with self.assertRaisesRegex(Blocked, 'unsafe_personal_runtime'):
                    with isolation._staging(personal=True) as root:
                        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
                        profile = root / 'profile'
                        (profile / 'marker').write_text('original')
                        profile.rename(saved)
                        if replacement == 'file':
                            profile.write_text('preserve')
                            profile.chmod(0o400)
                self.assertEqual((saved / 'marker').read_text(), 'original')
                self.assertTrue((root / 'settings.json').exists())
                if replacement == 'file':
                    self.assertEqual(profile.lstat().st_mode & 0o777, 0o400)
                    self.assertEqual(profile.read_text(), 'preserve')

    def test_cleanup_under_descriptor_exhaustion_fails_closed(self):
        before = set(os.listdir('/proc/self/fd'))
        limits = resource.getrlimit(resource.RLIMIT_NOFILE)
        try:
            with self.assertRaisesRegex(Blocked, 'unsafe_personal_runtime') as raised:
                with isolation._staging(personal=True) as root:
                    self.addCleanup(shutil.rmtree, root)
                    cache = root / 'profile/cache'
                    cache.mkdir()
                    (cache / 'marker').touch()
                    cache.chmod(0)
                    # Leave room for the profile and cache, but not the mount check.
                    with open(os.devnull), open(os.devnull) as second:
                        soft = second.fileno() + 1
                    resource.setrlimit(resource.RLIMIT_NOFILE, (soft, limits[1]))
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, limits)
        mode = cache.lstat().st_mode & 0o777
        cache.chmod(0o700)
        self.assertEqual(mode, 0)
        self.assertEqual(raised.exception.__cause__.errno, errno.EMFILE)
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)
        self.assertTrue((cache / 'marker').exists())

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

    def test_anonymous_uses_private_tempdir_even_if_personal_root_is_unsafe(self):
        if isolation.confinement_status() != 'ready':
            self.skipTest('requires Bubblewrap')
        unsafe = self.home / 'unsafe'
        (unsafe / '.git').mkdir(parents=True)
        private = self.home / 'private'
        private.mkdir(mode=0o700)
        with (patch.object(isolation, '_TEMP', unsafe), patch.dict(os.environ, TMPDIR=str(private)),
              patch.object(tempfile, 'tempdir', None)):
            self.assertEqual(isolation.confinement_status(), 'ready')
            with isolation._confined(package(), Path('/usr/bin/true'), [], lambda: True) as child:
                self.assertEqual(child.staging.parent, private)
                self.assertEqual(child.process.wait(timeout=2), 0)

    def test_ambient_tempdir_cannot_select_profile_or_checkout(self):
        target = self.profile / 'tmp'
        target.mkdir()
        alias = self.home / 'scratch'
        alias.symlink_to(target)
        repo = self.home / 'repo'
        (repo / '.git').mkdir(parents=True)
        with self.peer() as provider:
            for tmp in (target, alias, repo):
                with (self.subTest(tmp=tmp), patch.dict(os.environ, TMPDIR=str(tmp)),
                      patch.object(tempfile, 'tempdir', None),
                      provider.sandbox(package(), self.dest, lambda: True) as process):
                    self.assertFalse(process.staging.resolve().is_relative_to(self.home))
                    self.assertEqual(process.stdout.readline().strip(), b'["rates.py"]')

    def test_unsafe_staging_refused_before_project_write(self):
        staging = isolation._staging
        materialize = isolation.materialize

        @contextmanager
        def in_checkout(*, personal=False):
            with staging(personal=personal) as root:
                (root / '.git').touch()
                yield root

        def guard(view, directory):
            if view.files:
                self.fail('materialized a screened project in an unsafe directory')
            return materialize(view, directory)

        with (self.peer() as provider, patch.object(isolation, '_staging', in_checkout),
              patch.object(isolation, 'materialize', guard), self.assertRaisesRegex(Blocked, 'unsafe_personal_runtime')):
            with provider.sandbox(package(), self.dest, self.fail):
                self.fail('unexpected launch')

    @contextmanager
    def track_staging(self):
        staging = isolation._staging
        roots = []

        @contextmanager
        def capture(*, personal=False):
            with staging(personal=personal) as root:
                if personal:
                    roots.append(root)
                yield root

        with patch.object(isolation, '_staging', capture):
            yield roots

    def test_revocation_after_staging_prevents_launch_and_cleans_up(self):
        with (self.peer() as provider, self.track_staging() as staged,
              self.assertRaisesRegex(Blocked, 'authorization_withdrawn')):
            with provider.sandbox(package(), self.dest, lambda: not staged):
                self.fail('unexpected launch')
        self.assertEqual(len(staged), 1)
        self.assertFalse(staged[0].exists())

    def test_staged_inputs_rechecked_after_authorization(self):
        for name in ('profile', 'profile/history', 'settings.json', 'hosts'):
            def replace():
                root = roots[0]
                path = root / name
                if name == 'profile/history':
                    path.touch()
                else:
                    path.rename(root / 'moved')
                    path.symlink_to(self.profile)
                return True

            with (self.subTest(name=name), self.peer() as provider, self.track_staging() as roots,
                  self.assertRaises(Blocked) as raised):
                with provider.sandbox(package(), self.dest, replace):
                    self.fail('changed input launched')
            if name == 'profile':
                self.addCleanup(shutil.rmtree, roots[0], ignore_errors=True)
                self.assertEqual(raised.exception.code, 'unsafe_personal_runtime')
                self.assertEqual((roots[0] / 'profile').readlink(), self.profile)
                self.assertTrue((roots[0] / 'moved').is_dir())
            else:
                self.assertFalse(roots[0].exists())
            self.assertEqual((self.profile / 'history').read_text(), 'synthetic private data')

    def test_nested_files_sealed_and_hidden_from_host_argv(self):
        code = PEER[:PEER.index('    assert shared')] + """
    files = sorted(p for p in project.rglob('*') if p.is_file())
    assert len(files) == 1
    assert os.statvfs(files[0]).f_flag & os.ST_RDONLY
    print(json.dumps([str(files[0]), files[0].read_text()]), flush=True)
"""
        name = 'nested folder/--sensitive-name.py'
        start = isolation._start
        sealed = []

        def observe(command, root, **kwargs):
            if '--share-net' in command:
                self.assertNotIn(name, ' '.join(command))
                for fd in kwargs['pass_fds']:
                    if 'memfd:' in os.readlink(f'/proc/self/fd/{fd}'):
                        required = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL
                        self.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & required, required)
                        sealed.append(fd)
            return start(command, root, **kwargs)

        def substitute():
            # A host tree planted even at final authorization must never reach /project.
            project = roots[0] / 'project'
            self.assertFalse(project.exists())
            (project / name).parent.mkdir(parents=True)
            (project / name).write_text('unscreened')
            return True

        launch = isolation.LaunchAuthorization(lambda: True, substitute)
        with (self.peer(code) as provider, self.track_staging() as roots, patch.object(isolation, '_start', observe),
              provider.sandbox(package(name), self.dest, launch) as process):
            self.assertEqual((roots[0] / 'project' / name).read_text(), 'unscreened')
            self.assertEqual(json.loads(process.stdout.readline()), ['/project/' + name, 'rate = 12\n'])
            self.assertGreaterEqual(len(sealed), 2)
        self.assertFalse(roots[0].exists())

    def check_project_count(self, files):
        code = PEER[:PEER.index('    assert shared')] + """
    assert json.loads(input())['method'] == 'initialize'
    count = sum(p.is_file() for p in project.rglob('*'))
    print(json.dumps(dict(jsonrpc='2.0', id=1, result=dict(files=count))), flush=True)
"""
        with self.peer(code) as provider, provider.sandbox(package(files=files), self.dest, lambda: True) as process:
            transport = acp._Transport(process, time.monotonic() + 5)
            if len(files) > 1023:
                self.assertGreater(transport.input, 1023)
                self.assertGreater(transport.output, 1023)
            transport.send({'id': 1, 'method': 'initialize'})
            self.assertEqual(transport.receive()['result'], {'files': len(files)})

    def test_personal_project_high_descriptors(self):
        soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft != resource.RLIM_INFINITY and soft < 3000:
            self.skipTest('2,950 project files require additional descriptors for the launch')
        self.check_project_count({f'sub/file-{i}.py': b'ok' for i in range(2950)})

    def test_personal_project_argument_limit(self):
        self.check_project_count({})
        files = {f'sub/file-{i}.py': b'ok' for i in range(2951)}
        with self.peer() as provider:
            # Exercise the command budget without requiring thousands of memfds.
            sample = {f'sub/file-{i}.py': b'ok' for i in range(200)}
            longer = ['-B'] * 8400 + isolation._provider_arguments()
            with (patch.object(isolation, '_provider_arguments', return_value=longer),
                  self.assertRaisesRegex(Blocked, 'personal_project_too_large')):
                with provider.sandbox(package(files=sample), self.dest, self.fail):
                    self.fail('unexpected launch')
            with self.assertRaisesRegex(Blocked, 'personal_project_too_large'):
                with provider.sandbox(package(files=files), self.dest, self.fail):
                    self.fail('unexpected launch')

    def test_project_staging_resource_failure_closes_descriptors(self):
        create = os.memfd_create
        created = []

        def exhaust(*args, **kwargs):
            if created:
                raise OSError('synthetic descriptor limit')
            created.append(create(*args, **kwargs))
            return created[0]

        with (self.peer() as provider, self.track_staging() as roots, patch.object(os, 'memfd_create', exhaust),
              self.assertRaisesRegex(Blocked, 'staging_failed')):
            with provider.sandbox(package(), self.dest, self.fail):
                self.fail('unexpected launch')
        self.assertFalse(roots[0].exists())
        with self.assertRaises(OSError):
            os.fstat(created[0])

    def test_personal_project_rechecks_screening(self):
        changed = package()
        changed.files['rates.py'] = b'unscreened'
        for view in (changed, package('../escape'), package('AGENTS.md'), package('/absolute'),
                     package(files={'dir': b'ok', 'dir/name': b'ok'})):
            with self.subTest(view=view), self.peer() as provider, self.assertRaises(Blocked):
                with provider.sandbox(view, self.dest, self.fail):
                    self.fail('unsafe package launched')

    def test_settings_alias_refused_before_authorization(self):
        with self.peer() as provider, self.track_staging() as roots:
            create = os.memfd_create

            def substitute(*args, **kwargs):
                policy = roots[0] / 'settings.json'
                policy.unlink()
                policy.symlink_to(self.profile / 'history')
                return create(*args, **kwargs)

            with patch.object(os, 'memfd_create', substitute), self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, self.fail):
                    self.fail('unexpected launch')

    def test_startup_failure_removes_profile(self):
        start = isolation._start
        staged = []

        def fail_personal(command, root, **kwargs):
            if '--share-net' in command:
                staged.append(root)
                self.assertTrue((root / 'profile').is_dir())
                raise Blocked('confinement_startup_failed')
            return start(command, root, **kwargs)

        with (self.peer() as provider, patch.object(isolation, '_start', fail_personal),
              self.assertRaisesRegex(Blocked, 'confinement_startup_failed')):
            with provider.sandbox(package(), self.dest, lambda: True):
                self.fail('unexpected launch')
        self.assertEqual(len(staged), 1)
        self.assertFalse(staged[0].exists())

    def test_runtime_changes_before_launch(self):
        provider = self.candidate()
        with self.cli.open('ab') as stream:
            stream.write(b'changed')
        self.assertIn('personal_runtime_changed', provider.inspect_provider().reasons)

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
        for path in (self.cli, self.resolver, self.bundle, self.bus):
            def replace():
                path.rename(path.with_suffix('.old'))
                if path == self.bus:
                    replacement = self.enterContext(socket.socket(socket.AF_UNIX))
                    replacement.bind(str(path))
                else:
                    shutil.copy(path.with_suffix('.old'), path)
                return True

            with self.subTest(path=path), self.peer() as provider, self.assertRaises(Blocked):
                with provider.sandbox(package(), self.dest, replace):
                    self.fail('changed runtime launched')
