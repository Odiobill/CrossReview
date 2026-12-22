import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.vault_catalog import View
from crossreview.vault_index import listing
from crossreview.vault_paths import directory_id, identify, publish
from tests.repos import make_repo
from tests.vault_cases import VaultCase


class VaultIndexTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        root = identify(make_repo(base / 'vault'), make_repo(base / 'source'))
        self.parent = root.path / 'personal'
        self.parent.mkdir()
        self.view = View(root, 1, None, {'personal': True}, None,
                         {'personal': directory_id(self.parent)})
        self.index = self.parent / 'index.md'
        self.custom = b'---\ncustom: true\n---\n# My navigation\n'
        self.now = '2026-12-20'
        (self.parent / 'hello world.md').write_text('---\ntype: lesson\ntitle: Hello\n---\nBody\n')

    def test_custom_navigation(self):
        self.index.write_bytes(self.custom)
        self.assertEqual(listing(self.view, "personal", self.now, write=True), "repaired")
        self.assertTrue(self.index.read_bytes().startswith(self.custom))
        self.assertIn(b"hello%20world.md", self.index.read_bytes())
        self.assertEqual(listing(self.view, "personal", self.now, write=False), "current")

    def test_changed_underfoot(self):
        with self.assertRaisesRegex(Blocked, "conflict"):
            publish(self.view.root, "personal/index.md", b"new", "0" * 64, self.view.parents["personal"])

    def test_modes(self):
        self.assertEqual(listing(replace(self.view, collections={'personal': False}), 'personal', self.now, write=True), 'unmanaged')
        self.assertEqual(listing(self.view, 'personal', self.now, write=False), 'repair_needed')
        self.index.write_bytes(self.custom)
        with self.assertRaisesRegex(Blocked, 'conflict'):
            listing(replace(self.view, established=frozenset({'personal'})), 'personal', self.now, write=True)
        self.assertEqual(self.index.read_bytes(), self.custom)

    def test_no_clobber(self):
        self.index.write_bytes(self.custom)
        with self.assertRaisesRegex(Blocked, 'conflict'):
            publish(self.view.root, 'personal/index.md', b'new', 'absent', self.view.parents['personal'])
        self.assertEqual(self.index.read_bytes(), self.custom)

    def test_replaced_directory(self):
        import os
        from crossreview.vault_paths import os as path_os
        sync = os.fsync

        def replace_parent(fd):
            sync(fd)
            if self.parent.exists():
                self.parent.rename(self.parent.with_name('old'))
                self.parent.mkdir()

        with patch.object(path_os, 'fsync', side_effect=replace_parent):
            with self.assertRaises(Blocked):
                publish(self.view.root, 'personal/index.md', b'new', 'absent', self.view.parents['personal'])
        self.assertEqual(list(self.parent.iterdir()), [])
        self.assertEqual([p.name for p in self.parent.with_name('old').iterdir()], ['hello world.md'])

    def test_interrupted_write(self):
        with patch('crossreview.vault_paths.os.fsync', side_effect=OSError('interrupted')):
            with self.assertRaises(Blocked):
                publish(self.view.root, 'personal/index.md', b'new', 'absent', self.view.parents['personal'])
        self.assertEqual([p.name for p in self.parent.iterdir()], ['hello world.md'])

    def test_link_swap(self):
        import os
        sync = os.fsync
        original = self.parent / 'hello world.md'

        def swap(fd):
            sync(fd)
            self.index.unlink()
            self.index.symlink_to(original)

        self.index.write_bytes(self.custom)
        previous = original.read_bytes()
        with patch('crossreview.vault_paths.os.fsync', side_effect=swap):
            with self.assertRaises(Blocked):
                publish(self.view.root, 'personal/index.md', b'new', hashlib.sha256(self.custom).hexdigest(),
                        self.view.parents['personal'])
        self.assertEqual(original.read_bytes(), previous)

    def test_escaped_marker_and_description(self):
        (self.parent / 'bad.md').write_text('---\ntype: lesson\ntitle: "<!-- crossreview:end --> [click](bad)"\ndescription: "[bad](evil)"\n---\nBody\n')
        self.assertEqual(listing(self.view, 'personal', self.now, write=True), 'repaired')
        result = self.index.read_bytes()
        self.assertEqual(result.count(b'<!-- crossreview:end -->'), 1)
        self.assertIn(b'&lt;', result)
        self.assertNotIn(b'[bad](evil)', result)

    def test_noop_preserves_file(self):
        listing(self.view, 'personal', self.now, write=True)
        before = self.index.stat()
        self.assertEqual(listing(self.view, 'personal', self.now, write=True), 'current')
        self.assertEqual(before.st_mtime_ns, self.index.stat().st_mtime_ns)

    def test_ambiguous_marker_contexts(self):
        begin = b'<!-- crossreview:begin -->'
        end = b'<!-- crossreview:end -->'
        pair = begin + b'\n' + end + b'\n'
        for raw in (
            b'---\nexample: |\n  ' + begin + b'\n  ' + end + b'\n---\n',
            b'---\nexample: "' + begin + b' ' + end + b'"\n---\n',
            b'```markdown\n' + pair + b'```\n',
            b'~~~\n' + pair + b'~~~\n',
            b'paragraph ' + begin + b'\n' + end,
            pair + pair,
            end + b'\n' + begin + b'\n',
        ):
            with self.subTest(raw=raw):
                self.index.write_bytes(raw)
                with self.assertRaisesRegex(Blocked, 'conflict'):
                    listing(self.view, 'personal', self.now, write=True)
                self.assertEqual(self.index.read_bytes(), raw)

    def test_concurrent_target_changes(self):
        import os
        sync = os.fsync
        for expected in ('absent', hashlib.sha256(self.custom).hexdigest()):
            with self.subTest(expected=expected):
                if expected == 'absent':
                    self.index.unlink(missing_ok=True)
                else:
                    self.index.write_bytes(self.custom)

                def change(fd):
                    sync(fd)
                    self.index.write_bytes(b'editor change')

                with patch('crossreview.vault_paths.os.fsync', side_effect=change):
                    with self.assertRaisesRegex(Blocked, 'conflict'):
                        publish(self.view.root, 'personal/index.md', b'new', expected,
                                self.view.parents['personal'])
                self.assertEqual(self.index.read_bytes(), b'editor change')
                self.assertEqual(set(p.name for p in self.parent.iterdir()), {'index.md', 'hello world.md'})

    def test_yaml_round_trip_and_stale(self):
        import yaml
        self.assertEqual(listing(self.view, 'personal', self.now, write=True), 'repaired')
        fields = yaml.safe_load(self.index.read_text().split('---\n')[1])
        self.assertEqual(fields['okf_version'], '0.3')
        self.assertIsInstance(fields['title'], str)
        self.assertIsInstance(fields['description'], str)
        original = b'---\ncustom:\n  tags: [one, two]\ntitle: "Manual"\n---\n# More headings\n'
        self.index.write_bytes(original)
        (self.parent / 'old.md').write_text('---\ntype: lesson\ntitle: Old\nstale_after: "2020-01-01"\n---\nBody\n')
        (self.parent / 'retired.md').write_text('---\ntype: lesson\ntitle: Retired\nstatus: deprecated\n---\nBody\n')
        self.assertEqual(listing(self.view, 'personal', self.now, write=True), 'repaired')
        result = self.index.read_bytes()
        self.assertTrue(result.startswith(original))
        self.assertEqual(yaml.safe_load(result.decode().split('---\n')[1]),
                         yaml.safe_load(original.decode().split('---\n')[1]))
        self.assertIn(b'old.md) (stale: revalidate)', result)
        self.assertNotIn(b'retired.md', result)

    def test_incomplete_and_oversized_refused(self):
        self.index.write_bytes(self.custom)
        for target, limit in (('crossreview.vault_search.MAX_ENTRIES', 0),
                              ('crossreview.vault_index._MAX_BYTES', 1)):
            with self.subTest(target=target), patch(target, limit):
                self.assertEqual(listing(self.view, 'personal', self.now, write=True), 'repair_needed')
                self.assertEqual(self.index.read_bytes(), self.custom)


class ListingOwnershipTest(VaultCase):
    def test_mark_listed_persists_and_cancellation(self):
        from threading import Event
        self.control('connect', path=str(self.root))
        (self.root / 'personal').mkdir()
        identity = self.control('status')['unadopted']['personal']
        self.control('adopt', collection='personal', identity=identity, listing=True)
        args = dict(action='search')
        cancel = Event()
        with self.assertRaisesRegex(Blocked, 'cancelled'):
            with self.catalog.access(self.host, args, cancel) as view:
                self.assertFalse(view.established)
                cancel.set()
                self.catalog.mark_listed(view, 'personal')
        with self.catalog.access(self.host, args) as view:
            self.assertFalse(view.established)
            self.assertEqual(listing(view, 'personal', '2026-12-20', write=True), 'repaired')
            self.catalog.mark_listed(view, 'personal')
        with self.other.access(self.host, args) as view:
            self.assertEqual(view.established, frozenset({'personal'}))
