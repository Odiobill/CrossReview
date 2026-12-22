import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.repository import git_identity, resolve
from crossreview.vault_paths import checked, directory_id, identify, load
from tests.repos import link, make_repo, run


class VaultPathsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name)
        self.repo = self.source = make_repo(self.parent / 'source')
        self.link = link(self.repo, self.parent / 'linked')
        self.empty = self.parent / 'empty'
        self.empty.mkdir()
        run(self.empty, 'init', '-q')
        self.root = identify(self.empty, self.source)
        self.collection = self.empty / 'personal'
        self.collection.mkdir()
        self.note = self.collection / 'note.md'
        self.note.write_bytes(b'hello')
        (self.collection / 'alias').symlink_to(self.note)
        (self.empty / 'alias').symlink_to(self.collection)
        os.link(self.note, self.collection / 'hard')
        (self.collection / 'hard').unlink()
        other = self.collection / 'other'
        other.touch()
        os.link(other, self.collection / 'hard')
        os.mkfifo(self.collection / 'fifo')
        (self.empty / 'nested').mkdir()
        (self.empty / 'nested' / '.git').touch()
        self.unsafe = ('', '.', '..', '/etc/passwd', 'personal/../note.md',
                       'personal//note.md', 'personal/./note.md', 'personal/',
                       'personal\\note.md', '.git/config', 'nested/missing',
                       'personal/.hidden', 'personal/alias', 'alias/note.md',
                       'personal/fifo', 'personal/hard', 'personal/other')

    def test_empty_and_linked(self):
        self.assertEqual(identify(self.empty, self.source).path, self.empty)
        self.assertEqual(git_identity(self.link)[1], resolve(self.repo, None).key)
        with self.assertRaises(Blocked):
            resolve(self.empty, None)

    def test_escape(self):
        for rel in self.unsafe:
            with self.subTest(rel=rel), self.assertRaises(Blocked):
                checked(self.root, rel)
        self.assertEqual(checked(self.root, 'personal/new.md'), self.collection / 'new.md')

    def test_source_overlap_and_alias(self):
        below = self.source / 'subdir'
        below.mkdir()
        nested = below / 'nested'
        nested.mkdir()
        run(nested, 'init', '-q')
        workspace = self.parent / 'workspace'
        workspace.mkdir()
        self.assertEqual(identify(self.empty, workspace), self.root)
        for candidate, source in ((self.link, self.source), (self.source, below),
                                  (nested, below), (self.empty / 'personal', self.source),
                                  (self.empty, self.collection)):
            with self.subTest(candidate=candidate, source=source), self.assertRaises(Blocked):
                identify(candidate, source)
        alias = self.parent / 'alias'
        alias.symlink_to(self.empty)
        bare = self.parent / 'bare'
        bare.mkdir()
        run(bare, 'init', '--bare', '-q')
        for path in (alias, bare, Path('empty')):
            with self.assertRaises(Blocked):
                identify(path, self.source)

    def test_unregistered_metadata_alias(self):
        fake = self.parent / 'fake'
        fake.mkdir()
        (fake / '.git').write_text(f'gitdir: {self.empty / ".git"}\n')
        with self.assertRaises(Blocked):
            identify(fake, self.source)

    def test_linked_marker_replacement(self):
        vault = make_repo(self.parent / 'vault')
        first = link(vault, self.parent / 'first')
        second = link(vault, self.parent / 'second')
        connected = identify(first, self.source)
        self.assertEqual(checked(connected, 'file.txt'), first / 'file.txt')
        self.assertEqual(identify(second, self.source).key, connected.key)
        for replacement in ((second / '.git').read_bytes(),
                            f'gitdir: {vault / ".git"}\n'.encode()):
            (first / '.git').write_bytes(replacement)
            with self.assertRaises(Blocked):
                checked(connected, 'file.txt')

    def test_root_replacement(self):
        self.empty.rename(self.parent / 'old')
        self.empty.mkdir()
        run(self.empty, 'init', '-q')
        with self.assertRaises(Blocked):
            checked(self.root, 'new.md')

    def test_read_and_limits(self):
        parent_id = directory_id(self.collection)
        self.assertEqual(load(self.root, 'personal/note.md', parent_id), b'hello')
        with self.assertRaises(Blocked):
            load(self.root, 'personal/note.md', directory_id(self.empty))
        self.note.write_bytes(b'x' * (128 * 1024 + 1))
        with self.assertRaises(Blocked):
            load(self.root, 'personal/note.md', parent_id)
        index = self.collection / 'index.md'
        index.write_bytes(b'x' * (512 * 1024))
        self.assertEqual(len(load(self.root, 'personal/index.md', parent_id)), 512 * 1024)
        index.write_bytes(b'x' * (512 * 1024 + 1))
        with self.assertRaises(Blocked):
            load(self.root, 'personal/index.md', parent_id)

    def test_folder_swap_after_validation(self):
        parent_id = directory_id(self.collection)

        def swap(root, relative):
            result = checked(root, relative)
            self.collection.rename(self.empty / 'old')
            self.collection.mkdir()
            self.note.write_bytes(b'replacement')
            return result

        with patch('crossreview.vault_paths.checked', side_effect=swap), self.assertRaises(Blocked):
            load(self.root, 'personal/note.md', parent_id)

    def test_reused_inode_does_not_inherit_identity(self):
        import time

        folder = self.empty / 'shared'
        folder.mkdir()
        original = folder.stat()
        previous = directory_id(folder)
        folder.rmdir()
        time.sleep(.02)  # Ensure distinct birth timestamps even on a coarse clock.
        folder.mkdir()
        replacement = folder.stat()
        note = folder / 'note.md'
        note.write_bytes(b'changed')
        real_fstat = os.fstat
        real_lstat = Path.lstat

        def reused(info):
            if os.path.samestat(info, replacement):
                return os.stat_result((info.st_mode, original.st_ino, original.st_dev, *info[3:]))
            return info

        with patch.object(Path, 'lstat', lambda path: reused(real_lstat(path))), \
                patch('os.fstat', lambda fd: reused(real_fstat(fd))):
            self.assertTrue(os.path.samestat(folder.lstat(), original))
            self.assertNotEqual(directory_id(folder), previous)
            with self.assertRaises(Blocked):
                load(self.root, 'shared/note.md', previous)

    def test_missing_directory_birth_time_fails_closed(self):
        with patch('ctypes.CDLL') as library:
            library.return_value.statx.return_value = 0  # No requested bits in stx_mask.
            with self.assertRaises(Blocked):
                directory_id(self.collection)

    def test_strict_read_budget(self):
        parent_id = directory_id(self.collection)
        with patch('crossreview.vault_paths.os.fdopen') as opened:
            with self.assertRaises(Blocked):
                load(self.root, 'personal/note.md', parent_id, max_bytes=4)
            opened.assert_not_called()
        self.assertEqual(load(self.root, 'personal/note.md', parent_id, max_bytes=5), b'hello')
