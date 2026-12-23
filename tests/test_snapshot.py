from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.repository import git, resolve
from crossreview.snapshot import freeze, unchanged
from tests.cases import case
from tests.repos import make_repo, link, run


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a = make_repo(Path(temp.name) / 'a')
        self.base = resolve(self.a, None).head

    def job(self, kind='ordinary', **kwargs):
        return replace(case(kind), base=self.base, head=None, context_paths=(), **kwargs)

    def commit(self, value):
        (self.a / 'file.txt').write_text(value)
        run(self.a, 'commit', '-qam', value)
        return resolve(self.a, None).head

    def materials(self, job):
        for role, name in job.artifacts:
            path = self.a / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(role)
        return job

    def test_selected_worktree_only(self):
        b = link(self.a, self.a.parent / 'b')
        (self.a / 'file.txt').write_text('from A\n')
        (b / 'file.txt').write_text('from B\n')
        (b / 'unselected.txt').write_text('private')
        snap = freeze(resolve(b, None), self.job(target_mode='working'))
        self.assertEqual(snap.files['file.txt'], b'from B\n')
        self.assertNotIn('unselected.txt', snap.files)
        (b / 'file.txt').write_text('changed again\n')
        self.assertFalse(unchanged(snap))

    def test_task_and_fix_ranges(self):
        first = self.commit('first')
        second = self.commit('second')
        task = self.materials(self.job('task'))
        snap = freeze(resolve(self.a, None), replace(task, head=second))
        self.assertEqual(snap.commits, (first, second))
        self.assertIn(b'synthetic', snap.diff)
        self.assertIn(b'second', snap.diff)
        third = self.commit('third')
        fix = self.materials(self.job('fix'))
        snap = freeze(resolve(self.a, None), replace(fix, base=second, head=third))
        self.assertEqual(snap.commits, (third,))
        self.assertNotIn(b'synthetic', snap.diff)

    def test_branch_merge_base(self):
        run(self.a, 'branch', 'other')
        head = self.commit('head')
        run(self.a, 'checkout', '-q', 'other')
        other = self.commit('other')
        job = self.materials(self.job('branch'))
        snap = freeze(resolve(self.a, None), replace(job, base=other, head=head))
        self.assertEqual(snap.base, self.base)

    def test_draft_edit(self):
        job = self.materials(self.job('document', target_mode='draft'))
        snap = freeze(resolve(self.a, None), job)
        self.assertTrue(unchanged(snap))
        (self.a / dict(job.artifacts)['document']).write_text('edited')
        self.assertFalse(unchanged(snap))

    def test_missing_base(self):
        with self.assertRaises(Blocked):
            freeze(resolve(self.a, None), replace(self.job(), base='missing'))

    def test_symlink_intermediate_and_nested_repository(self):
        outside = self.a.parent / 'outside'
        outside.mkdir()
        (outside / 'file').write_text('secret')
        (self.a / 'link').symlink_to(outside, target_is_directory=True)
        for selected in ('link/file', 'nested/file.txt'):
            if selected.startswith('nested'):
                make_repo(self.a / 'nested')
            with self.assertRaises(Blocked):
                freeze(resolve(self.a, None), self.job(target_mode='working', untracked_paths=(selected,)))

    def test_moving_submodule_head_invalidates_working_snapshot(self):
        module = make_repo(self.a.parent / 'module')
        run(module, 'commit', '--allow-empty', '-qm', 'second')
        run(self.a, '-c', 'protocol.file.allow=always', 'submodule', 'add', str(module), 'nested')
        run(self.a, 'commit', '-qm', 'pin module')
        repo = resolve(self.a, None)
        job = replace(self.job(target_mode='working'), base='HEAD')
        snap = freeze(repo, job)
        self.assertTrue(unchanged(snap))
        run(self.a / 'nested', 'checkout', '-q', '--detach', 'HEAD^')
        self.assertFalse(unchanged(snap))
        with self.assertRaisesRegex(Blocked, 'unsupported_file'):
            freeze(repo, job)

    def test_working_selection_and_staleness_never_run_clean_filter(self):
        (self.a / '.git/info/attributes').write_text('file.txt filter=marker\n')
        run(self.a, 'config', 'filter.marker.clean', "touch filter-ran; printf 'synthetic\\n'")
        source = self.a / 'file.txt'
        marker = self.a / 'filter-ran'
        source.write_bytes(b'changed12\n')
        snap = freeze(resolve(self.a, None), self.job(target_mode='working'))
        self.assertFalse(marker.exists())
        self.assertEqual(snap.files, {'file.txt': b'changed12\n'})
        self.assertIn(b'+changed12', snap.diff)
        self.assertTrue(unchanged(snap))
        source.write_bytes(b'changed34\n')
        self.assertFalse(unchanged(snap))
        self.assertFalse(marker.exists())

    def test_unrecognized_index_metadata_fails_closed(self):
        def changed_format(root, *args):
            if args[0] == 'ls-files':
                return git(root, 'ls-files', '-v', '--stage', '-z')
            return git(root, *args)
        with (patch('crossreview.snapshot.git', changed_format),
              self.assertRaisesRegex(Blocked, 'unsupported_index')):
            freeze(resolve(self.a, None), self.job(target_mode='working'))

    def test_metadata_discovery_preserves_unusual_names_and_checks_ctime(self):
        name = 'tab\t newline\n  size: 12'
        source = self.a / name
        source.write_text('before')
        run(self.a, 'add', name)
        run(self.a, 'commit', '-qm', 'odd path')
        old = source.stat()
        source.write_text('edited')
        os.utime(source, ns=(old.st_atime_ns, old.st_mtime_ns))
        job = replace(self.job(target_mode='working'), base='HEAD')
        snap = freeze(resolve(self.a, None), job)
        self.assertEqual(snap.files, {name: b'edited'})

    def test_working_staleness_despite_index_hints(self):
        for flag in ('assume-unchanged', 'skip-worktree'):
            with self.subTest(flag=flag):
                source = self.a / 'file.txt'
                source.write_text('synthetic\n')
                run(self.a, 'update-index', '--' + flag, 'file.txt')
                snap = freeze(resolve(self.a, None), self.job(target_mode='working'))
                source.write_text('edited')
                fresh = unchanged(snap)
                run(self.a, 'update-index', '--no-' + flag, 'file.txt')
                self.assertFalse(fresh)

    def test_sparse_absence_is_not_a_deletion(self):
        run(self.a, 'update-index', '--skip-worktree', 'file.txt')
        (self.a / 'file.txt').unlink()
        snap = freeze(resolve(self.a, None), self.job(target_mode='working'))
        self.assertEqual(snap.diff, b'')
        self.assertFalse(snap.before)

    def test_sparse_changes_use_index_bytes_when_absent(self):
        for staged in (False, True):
            with self.subTest(staged=staged):
                source = self.a / 'file.txt'
                value = 'staged' if staged else 'committed'
                source.write_text(value)
                run(self.a, 'add', 'file.txt')
                if not staged:
                    run(self.a, 'commit', '-qm', value)
                run(self.a, 'update-index', '--skip-worktree', 'file.txt')
                source.unlink()
                snap = freeze(resolve(self.a, None), self.job(target_mode='working'))
                run(self.a, 'update-index', '--no-skip-worktree', 'file.txt')
                self.assertEqual(snap.files, {'file.txt': value.encode()})
                self.assertEqual(snap.before, {'file.txt': b'synthetic\n'})
                self.assertIn(b'+' + value.encode(), snap.diff)
                source.write_text('mutated')
                self.assertFalse(unchanged(snap))

    def test_unchanged_symlink_with_new_stat_is_not_selected(self):
        link = self.a / 'link'
        link.symlink_to('file.txt')
        run(self.a, 'add', 'link')
        run(self.a, 'commit', '-qm', 'unchanged symlink')
        link.unlink()
        link.symlink_to('file.txt')
        job = replace(self.job(target_mode='working'), base='HEAD')
        for flag in ('assume-unchanged', 'skip-worktree'):
            with self.subTest(flag=flag):
                run(self.a, 'update-index', '--' + flag, 'link')
                try:
                    snap = freeze(resolve(self.a, None), job)
                except Blocked as error:
                    self.fail(f'unrelated symlink blocked the review: {error.code}')
                finally:
                    run(self.a, 'update-index', '--no-' + flag, 'link')
                self.assertEqual(snap.diff, b'')
        link.unlink()
        link.symlink_to('elsewhere')
        with self.assertRaisesRegex(Blocked, 'unsupported_file'):
            freeze(resolve(self.a, None), job)

    def test_staged_deletion_does_not_read_untracked_replacement(self):
        run(self.a, 'rm', '--cached', 'file.txt')
        (self.a / 'file.txt').write_text('private replacement')
        repo = resolve(self.a, None)
        job = self.job(target_mode='working')
        snap = freeze(repo, job)
        self.assertNotIn('file.txt', snap.files)
        self.assertEqual(snap.before['file.txt'], b'synthetic\n')
        self.assertNotIn(b'private replacement', snap.diff)
        selected = freeze(repo, replace(job, untracked_paths=('file.txt',)))
        self.assertEqual(selected.files['file.txt'], b'private replacement')
