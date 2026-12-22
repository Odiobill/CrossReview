from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import replace
import os
from threading import Event
from unittest.mock import patch

from crossreview import vault_catalog
from crossreview.contracts import Blocked
from crossreview.repository import git_identity
from tests.repos import link, make_repo, run
from tests.test_receipts import DEST, JOB, PACKAGE
from tests.vault_cases import VaultCase


class CatalogTests(VaultCase):
    def connect(self):
        return self.control('connect', path=str(self.root))['generation']

    def save(self, generation, collection='current', host=None):
        args = dict(action='save', expected='absent', collection=collection, generation=generation)
        return self.catalog.access(host or self.host, args)

    def test_replace_collection(self):
        folder = self.root / "shared"
        folder.mkdir()
        self.control("connect", path=str(self.root))
        observed = self.control("status")["unadopted"]["shared"]
        self.control("adopt", collection="shared", identity=observed, listing=False)
        folder.rename(self.root / "previous")
        folder.mkdir()
        self.assertIn("shared", self.control("status")["unadopted"])

    def test_other_host_revokes(self):
        self.control("connect", path=str(self.root))
        old = self.control("status")["generation"]
        self.other.manage(self.host, dict(action="disconnect", generation=old))
        with self.assertRaisesRegex(Blocked, "stale_generation"):
            self.catalog.manage(self.host, dict(action="bind", collection="projects/atlas", generation=old))

    def test_disconnect_and_replacement(self):
        gen = self.connect()
        self.assertEqual(self.connect(), gen)
        self.assertTrue(self.other.connected())
        self.root.rename(self.base / 'old')
        make_repo(self.root)
        self.assertTrue(self.control('status')['issues'])
        with self.assertRaises(Blocked), self.save(gen, 'shared'):
            self.fail()
        self.control('disconnect')
        self.assertFalse(self.other.connected())
        with self.assertRaisesRegex(Blocked, 'stale_generation'), self.save(gen):
            self.fail()

    def test_owner_prevents_switch(self):
        gen = self.connect()
        candidate = make_repo(self.base / 'candidate')
        key = git_identity(candidate)[1]
        grant = self.store.decide(self.store.begin(key, DEST, 'a', True), 'accept')
        claim = self.ledger.claim(grant, self.host, JOB, PACKAGE)
        self.store.disable(key)
        with self.assertRaisesRegex(Blocked, 'vault_external_active'):
            self.control('connect', path=str(candidate))
        self.assertEqual(self.control('status')['generation'], gen)
        with self.store.transaction() as con:
            self.assertEqual(self.store.vault_key(con), git_identity(self.root)[1])
        self.ledger.release(claim)
        self.control('connect', path=str(candidate))
        self.assertIsNotNone(self.store.begin(git_identity(self.host.primary)[1], DEST, 'a', True))

    def test_cancelled_waiter(self):
        gen = self.connect()
        event = Event()
        with ThreadPoolExecutor() as pool:
            with self.catalog.access(self.host, dict(action='search'), event) as view:
                self.assertIs(view.cancel, event)
                self.store.offline_status('another')
                cancel = Event()
                pending = pool.submit(self.other.manage, self.host, dict(action='disconnect', generation=gen), cancel)
                with self.assertRaises(TimeoutError):
                    pending.result(.1)
                cancel.set()
                with self.assertRaisesRegex(Blocked, 'cancelled'):
                    pending.result(2)
        self.assertTrue(self.catalog.connected())

    def test_stale_adoption_and_decline(self):
        name = 'projects/atlas'
        folder = self.root / name
        folder.mkdir(parents=True)
        gen = self.connect()
        old = self.control('status')['unadopted'][name]
        folder.rename(self.root / 'old')
        folder.mkdir()
        for action in ('adopt', 'detach'):
            fields = dict(listing=True, bind=True) if action == 'adopt' else {}
            with self.assertRaises(Blocked):
                self.control(action, collection=name, identity=old, **fields)
        status = self.control('status')
        self.assertIsNone(status['project'])
        self.assertEqual(status['generation'], gen)
        identity = status['unadopted'][name]
        self.control('adopt', collection=name, identity=identity, listing=False, bind=True)
        self.control('disconnect')
        gen = self.connect()
        with self.catalog.access(self.host, dict(action='search')) as view:
            self.assertEqual(view.project, name)
            self.assertEqual(view.collections, {name: False})
            self.assertEqual(view.parents, {name: identity})
        self.other.manage(self.host, dict(action='detach', generation=gen, collection=name, identity=identity))
        with self.assertRaisesRegex(Blocked, 'stale_generation'), self.save(gen):
            self.fail()
        self.assertEqual(self.control('status')['declined'], {name: identity})
        folder.rename(self.root / 'removed')
        with self.assertRaises(Blocked), self.save(self.connect()):
            self.fail()
        self.assertFalse(folder.exists())

    def test_lazy_binding_and_collision(self):
        nested = self.host.primary / 'nested'
        nested.mkdir()
        with self.save(self.connect(), host=replace(self.host, primary=nested)) as view:
            self.assertEqual(view.target, 'projects/atlas')
            self.assertEqual(view.collections, {'projects/atlas': True})
        gen = self.control('status')['generation']
        self.assertEqual(view.generation, gen)
        linked = replace(self.host, primary=link(self.host.primary, self.base / 'linked'))
        with self.catalog.access(linked, dict(action='search')) as view:
            self.assertEqual(view.project, 'projects/atlas')
        (self.base / 'other').mkdir()
        clone = replace(self.host, primary=make_repo(self.base / 'other' / 'atlas'))
        with self.assertRaises(Blocked), self.save(gen, host=clone):
            self.fail()
        self.catalog.manage(clone, dict(action='bind', generation=gen, collection='projects/atlas'))
        with self.catalog.access(clone, dict(action='search')) as view:
            self.assertEqual(view.project, 'projects/atlas')
        plain = replace(self.host, primary=self.base / 'other')
        with self.save(view.generation, 'projects/atlas', plain) as v:
            self.assertIsNone(v.project)
            self.assertEqual(v.target, 'projects/atlas')

    def test_empty_source_and_existing_folder(self):
        source = self.base / 'New App'
        source.mkdir()
        run(source, 'init', '-q')
        host = replace(self.host, primary=source)
        with self.save(self.connect(), host=host) as view:
            self.assertEqual(view.project, 'projects/new-app')
        (self.root / 'projects/atlas').mkdir()
        with self.assertRaises(Blocked), self.save(view.generation):
            self.fail()
        self.assertIsNone(self.control('status')['project'])

    def test_temporary_collection_populated(self):
        self.check_temporary_change('populate')

    def test_stale_temporary_scan_does_not_publish_external_data(self):
        self.check_temporary_change('stale')

    def test_temporary_collection_replaced(self):
        self.check_temporary_change('replace')

    def check_temporary_change(self, change):
        gen = self.connect()
        original = vault_catalog._identity

        scandir = os.scandir
        pinned = None

        def scan(path):
            # Emulate Btrfs returning the pre-write view on the original fd.
            if change == 'stale' and path == pinned:
                return scandir(empty)
            return scandir(path)

        if change == 'stale':
            empty = self.base / 'empty'
            empty.mkdir()

        def race(path, child):
            nonlocal pinned
            identity = original(path, child)
            if path == self.root / 'shared' and not path.exists():
                temp = next(self.root.glob('.crossreview-*'))
                pinned = child
                if change != 'replace':
                    (temp / 'unapproved.md').write_text('external')
                else:
                    temp.rename(self.root / 'old')
                    temp.mkdir()
            return identity

        with patch.object(vault_catalog, '_identity', race), patch('os.scandir', scan):
            with self.assertRaises(Blocked), self.save(gen, 'shared'):
                self.fail()
        self.assertFalse((self.root / 'shared').exists())
        remaining = next(self.root.glob('.crossreview-*'))
        if change != 'replace':
            self.assertEqual((remaining / 'unapproved.md').read_text(), 'external')

    def test_first_project_populated_during_publication_requires_adoption(self):
        gen = self.connect()
        name = 'projects/atlas'
        folder = self.root / name
        libc = vault_catalog.ctypes.CDLL(None)
        rename = libc.renameat2

        def publish(parent, temporary, dest, leaf, flags):
            (folder.parent / os.fsdecode(temporary) / 'unapproved.md').write_text('external')
            return rename(parent, temporary, dest, leaf, flags)

        with patch.object(libc, 'renameat2', publish), patch.object(vault_catalog.ctypes, 'CDLL', return_value=libc):
            with self.assertRaises(Blocked), self.save(gen):
                self.fail()
        self.assertEqual((folder / 'unapproved.md').read_text(), 'external')
        status = self.control('status')
        self.assertEqual(status['generation'], gen)
        self.assertIsNone(status['project'])
        self.assertEqual(status['managed'], {})
        self.assertIn(name, status['unadopted'])
        with self.assertRaisesRegex(Blocked, 'adoption_required'), self.save(gen, name):
            self.fail()

    def test_creation_race(self):
        gen = self.connect()
        original = os.mkdir

        def race(*args, **kwargs):
            original(self.root / 'shared')
            return original(*args, **kwargs)

        remove = os.rmdir

        def replace_before_removal(path, *, dir_fd):
            # A different directory can occupy the name after the last stat.
            staging = self.root / os.fsdecode(path)
            staging.rename(self.root / 'previous')
            original(staging)
            return remove(path, dir_fd=dir_fd)

        with patch('os.mkdir', race), patch('os.rmdir', replace_before_removal):
            with self.assertRaises(Blocked), self.save(gen, 'shared'):
                self.fail()
        self.assertEqual(len(list(self.root.glob('.crossreview-*'))), 1)
        self.assertIn('shared', self.control('status')['unadopted'])

    def test_exhausted(self):
        self.connect()
        with self.store.transaction() as con:
            con.execute('UPDATE vault_catalog SET generation=?', (2**53 - 1,))
        with self.assertRaisesRegex(Blocked, 'generation_exhausted'), self.save(2**53 - 1):
            self.fail()
        self.assertFalse((self.root / 'projects').exists())

    def test_store_overlap(self):
        run(self.store.path.parent, 'init', '-q')
        with self.assertRaises(Blocked):
            self.control('connect', path=str(self.store.path.parent))

    def test_replacement_at_creation(self):
        gen = self.connect()
        original = os.mkdir
        folder = self.root / 'shared'

        def swap(*args, **kwargs):
            original(*args, **kwargs)
            if folder.exists():
                folder.rename(self.root / 'old')
            original(folder)
            (folder / 'existing.md').write_text('external')

        with patch('os.mkdir', swap), self.assertRaises(Blocked), self.save(gen, 'shared'):
            self.fail()
        self.assertIn('shared', self.control('status')['unadopted'])

    def test_project_changes_during_access(self):
        with self.save(self.connect()):
            pass
        with self.assertRaisesRegex(Blocked, 'project_changed'):
            with self.catalog.access(self.host, dict(action='search')):
                self.host.primary.rename(self.base / 'former')
                make_repo(self.host.primary)

    def test_generation_exhaustion_blocks_existing_saves(self):
        with self.save(self.connect()):
            pass
        with self.store.transaction() as con:
            con.execute('UPDATE vault_catalog SET generation=?', (2**53 - 1,))
        with self.assertRaisesRegex(Blocked, 'generation_exhausted'), self.save(2**53 - 1):
            self.fail()
