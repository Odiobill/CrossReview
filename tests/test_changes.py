from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from crossreview import repository, screen, snapshot
from crossreview.changes import capture, observe, stable
from crossreview.contracts import Blocked
from crossreview.repository import resolve
from tests.cases import implementation
from tests.repos import link, make_repo, run
from tests.test_screen import SECRET


class ChangesTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = make_repo(Path(temp.name) / 'repo')
        self.repo = resolve(self.root, None)
        self.file = self.root / 'file.txt'

    def test_staged_reversal(self):
        self.file.write_text('staged')
        run(self.root, 'add', 'file.txt')
        self.file.write_text('synthetic\n')
        with self.assertRaises(Blocked) as error:
            capture(self.repo, implementation())
        self.assertEqual(error.exception.paths, ('file.txt',))
        before = capture(self.repo, implementation(include_existing=('file.txt',)))
        self.assertEqual(before.preimages['file.txt'], (b'synthetic\n', '100644'))
        self.assertEqual(observe(before)['changed_paths'], [])

    def test_dirty_inputs_and_returns_to_head(self):
        new = self.root / 'untracked'
        new.write_text('personal')
        paths = ('file.txt', 'untracked')
        for change in ('unstaged', 'staged', 'deleted'):
            if change == 'deleted':
                self.file.unlink()
            else:
                self.file.write_text(change)
            if change == 'staged':
                run(self.root, 'add', 'file.txt')
            with self.subTest(change=change), self.assertRaises(Blocked) as error:
                capture(self.repo, implementation(write_paths=paths))
            self.assertEqual(error.exception.paths, paths)
            job = implementation(write_paths=paths, include_existing=paths)
            before = capture(self.repo, job)
            self.file.write_text('synthetic\n')
            result = observe(before)
            self.assertTrue(result['complete'])
            self.assertEqual(result['changed_paths'], ['file.txt'])
            self.assertEqual(result['changes']['file.txt']['kind'],
                             'added' if change == 'deleted' else 'modified')

    def test_observe_net_changes(self):
        job = implementation(write_paths=('file.txt', 'new/name.txt'))
        before = capture(self.repo, job)
        self.assertIsNone(before.preimages['new/name.txt'])
        (self.root / 'new').mkdir()
        self.file.rename(self.root / 'new/name.txt')
        (self.root / 'extra.txt').write_text('extra')
        result = observe(before)
        self.assertTrue(result['complete'])
        self.assertEqual(result['unexpected_paths'], ['extra.txt'])
        self.assertEqual(result['changed_paths'], ['extra.txt', 'file.txt', 'new/name.txt'])
        self.assertEqual(result['changes']['file.txt']['kind'], 'deleted')
        self.assertEqual(result['changes']['new/name.txt']['kind'], 'added')
        original = dict(sha256=sha256(b'synthetic\n').hexdigest(), mode='100644')
        self.assertEqual(result['assigned']['file.txt'], dict(before=original, after=None))
        self.assertEqual(result['assigned']['new/name.txt'], dict(before=None, after=original))

    def test_mode_and_index(self):
        before = capture(self.repo, implementation())
        self.file.touch()
        run(self.root, 'update-index', '--refresh')
        self.assertTrue(stable(before))
        self.assertEqual(before, capture(self.repo, implementation()))
        self.file.chmod(0o755)
        self.assertTrue(stable(before))
        self.assertEqual(observe(before)['changes']['file.txt']['kind'], 'mode_changed')
        with self.assertRaises(Blocked):
            capture(self.repo, implementation())
        run(self.root, 'add', 'file.txt')
        self.assertFalse(stable(before))
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertIn('index_changed', result['limitations'])
        self.assertEqual(result['changed_paths'], ['file.txt'])

    def test_staging_empty_intent_to_add_changes_logical_index(self):
        (self.root / 'empty').touch()
        run(self.root, 'add', '--intent-to-add', 'empty')
        self.assertEqual(run(self.root, 'diff', '--cached', '--name-only'), b'')
        before = capture(self.repo, implementation())
        run(self.root, 'add', 'empty')
        self.assertEqual(run(self.root, 'diff', '--cached', '--name-only'), b'empty\n')
        self.assertFalse(stable(before))
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertIn('index_changed', result['limitations'])
        self.assertEqual(result['changed_paths'], [])

    def test_assume_unchanged_is_logical_drift(self):
        before = capture(self.repo, implementation())
        run(self.root, 'update-index', '--assume-unchanged', 'file.txt')
        self.assertFalse(stable(before))
        self.assertIn('index_changed', observe(before)['limitations'])

    def test_literal_colon_prefixed_additions(self):
        (self.root / '.gitignore').write_text(':ignored\nordinary\n')
        with self.assertRaisesRegex(Blocked, 'ignored_path'):
            capture(self.repo, implementation(write_paths=(':ignored',)))
        before = capture(self.repo, implementation(write_paths=(':ordinary',)))
        self.assertIsNone(before.preimages[':ordinary'])

    def test_branch_head_and_linked_detach(self):
        linked = link(self.root, self.root.parent / 'linked')
        before = capture(resolve(linked, None), implementation())
        run(linked, 'checkout', '-qb', 'another')
        self.assertFalse(stable(before))
        self.assertIn('branch_changed', observe(before)['limitations'])
        run(linked, 'commit', '--allow-empty', '-qm', 'next')
        self.assertIn('head_changed', observe(before)['limitations'])

    def test_replacement_is_never_scanned(self):
        before = capture(self.repo, implementation())
        self.root.rename(self.root.parent / 'previous')
        make_repo(self.root)
        (self.root / 'other.txt').write_text('different checkout')
        self.assertFalse(stable(before))
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertEqual(result['changed_paths'], [])
        self.assertIn('repository_changed', result['limitations'])

    def test_ignore_rules_and_visible_files(self):
        ignore = self.root / '.gitignore'
        ignore.write_text('ignored/\n')
        for name in ('ignored/add', 'ignored/new/dir/file.txt'):
            with self.assertRaises(Blocked):
                capture(self.repo, implementation(write_paths=(name,)))
        visible = self.root / 'visible'
        visible.write_text('before')
        before = capture(self.repo, implementation())
        (self.root / 'ignored').mkdir()
        (self.root / 'ignored/output').write_text('build')
        self.assertEqual(observe(before)['changed_paths'], [])
        ignore.write_text('ignored/\nvisible\n')
        visible.write_text('after')
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertEqual(result['changed_paths'], ['.gitignore', 'visible'])
        self.assertIn('ignore_rules_changed', result['limitations'])

    def test_force_staged_ignored_addition_is_unsupported(self):
        (self.root / '.gitignore').write_text('ignored\n')
        (self.root / 'ignored').write_text('existing')
        run(self.root, 'add', '-f', 'ignored')
        job = implementation(write_paths=('ignored',), include_existing=('ignored',))
        with self.assertRaises(Blocked):
            capture(self.repo, job)

    def test_final_scan_keeps_supported_observations(self):
        before = capture(self.repo, implementation())
        self.file.write_text('partial')
        (self.root / 'alias').symlink_to(self.file)
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertIn('file.txt', result['changed_paths'])
        self.assertEqual(result['assigned']['file.txt']['after']['sha256'], sha256(b'partial').hexdigest())

    def test_scan_detects_tracked_change_while_reading_another_file(self):
        (self.root / 'later').write_text('other')
        read = snapshot._read

        def concurrent_edit(repo, name, *args, **kwargs):
            if name == 'later':
                self.file.write_text('during scan')
            return read(repo, name, *args, **kwargs)

        with patch.object(snapshot, '_read', concurrent_edit), self.assertRaises(Blocked):
            capture(self.repo, implementation())

    def test_clean_unselected_content_does_not_consume_snapshot_budget(self):
        with patch.object(snapshot, 'MAX_BYTES', 4):
            job = implementation(write_paths=('new',))
            before = capture(self.repo, job)
            (self.root / 'new').write_text('ok')
            self.assertTrue(observe(before)['complete'])

    def test_case_insensitive_inventory_can_hide_a_second_file(self):
        run(self.root, 'config', 'core.ignoreCase', 'yes')
        (self.root / 'FILE.txt').write_text('extra')
        with self.assertRaisesRegex(Blocked, 'unsupported_ignore_case'):
            capture(self.repo, implementation())

    def test_case_setting_change_can_hide_an_ignored_addition(self):
        (self.root / '.gitignore').write_text('*.LOG\n')
        run(self.root, 'config', 'core.ignoreCase', 'false')
        before = capture(self.repo, implementation())
        run(self.root, 'config', 'core.ignoreCase', 'true')
        (self.root / 'hidden.log').write_text('extra')
        result = observe(before)
        self.assertFalse(result['complete'])
        self.assertIn('unsupported_ignore_case', result['limitations'])

    @patch.object(repository, 'INVENTORY_TIMEOUT', 0.25)
    def test_fifo_ignore_file_bounds_capture_and_observation(self):
        before = capture(self.repo, implementation())
        (self.root / 'nested').mkdir()
        for path in (self.root / '.gitignore', self.root / 'nested/.gitignore'):
            with self.subTest(path=path):
                os.mkfifo(path)
                try:
                    with self.assertRaisesRegex(Blocked, 'incomplete_inventory'):
                        capture(self.repo, implementation())
                    result = observe(before)
                    self.assertFalse(result['complete'])
                    self.assertIn('incomplete_inventory', result['limitations'])
                finally:
                    path.unlink()

    @patch.object(repository, 'INVENTORY_TIMEOUT', 0.25)
    def test_fifo_ignore_file_bounds_check_ignore(self):
        os.mkfifo(self.root / '.gitignore')
        with self.assertRaisesRegex(Blocked, 'incomplete_inventory'):
            repository.git(self.root, 'check-ignore', '--no-index', '--', './new', inventory_limit=1024)

    def test_local_excludes(self):
        before = capture(self.repo, implementation())
        (self.root / '.git/info/exclude').write_text('new.txt\n')
        self.assertFalse(observe(before)['complete'])
        with self.assertRaises(Blocked):
            capture(self.repo, implementation(write_paths=('new.txt',)))

    def test_unsupported_and_incomplete(self):
        before = capture(self.repo, implementation())
        (self.root / 'dir').mkdir()
        with self.assertRaises(Blocked):
            capture(self.repo, implementation(write_paths=('dir',)))
        with self.assertRaises(Blocked):
            capture(self.repo, implementation(context_paths=('absent',)))
        alias = self.root / 'alias'
        for target in (self.file, self.root.parent):
            alias.symlink_to(target)
            with self.assertRaises(Blocked):
                capture(self.repo, implementation(write_paths=('alias/x',)))
            self.assertFalse(observe(before)['complete'])
            alias.unlink()
        os.link(self.file, alias)
        with self.assertRaises(Blocked):
            capture(self.repo, implementation(include_existing=('file.txt',)))
        alias.unlink()
        make_repo(self.root / 'nested')
        with self.assertRaises(Blocked):
            capture(self.repo, implementation(write_paths=('nested/file.txt',)))
        self.assertFalse(observe(before)['complete'])

    def test_observation_truncation_prevents_completion(self):
        before = capture(self.repo, implementation())
        for number in range(20):
            (self.root / str(number)).write_text('new')
        with patch('crossreview.changes.MAX_RESPONSE', 1024):
            result = observe(before)
        self.assertFalse(result['complete'])
        self.assertTrue(result['truncated'])
        self.assertIn('observation_truncated', result['limitations'])
        self.assertLessEqual(len(json.dumps(result)), 1024)

    def test_limits(self):
        before = capture(self.repo, implementation())
        (self.root / 'new').write_bytes(b'12345')
        for limit, value in (('MAX_FILES', 1), ('MAX_BYTES', 13)):
            with self.subTest(limit=limit), patch.object(snapshot, limit, value):
                with self.assertRaises(Blocked):
                    capture(self.repo, implementation())
                self.assertFalse(observe(before)['complete'])

    def test_raw_comparison_without_filters_or_index_write(self):
        (self.root / '.git/info/attributes').write_text('file.txt filter=marker\n')
        run(self.root, 'config', 'filter.marker.clean', "touch filter-ran; printf 'synthetic\\n'")
        index = self.root / '.git/index'
        original = index.read_bytes()
        before = capture(self.repo, implementation())
        self.file.write_text('changed12\n')
        self.assertEqual(observe(before)['changed_paths'], ['file.txt'])
        with self.assertRaises(Blocked):
            capture(self.repo, implementation())
        self.assertFalse((self.root / 'filter-ran').exists())
        self.assertEqual(index.read_bytes(), original)

    def test_local_only_baseline(self):
        self.file.write_bytes(b'UNRELATED_TOKEN' + SECRET)
        (self.root / 'private').write_bytes(b'UNRELATED_TOKEN' + SECRET)
        (self.root / 'readme').write_text('reference')
        job = implementation(task_id='local-id', plan='local-plan', write_paths=('new',),
                             context_paths=('readme',))
        before = capture(self.repo, job)
        package = screen.prepare_edit(before, job)
        self.assertNotIn(b'UNRELATED_TOKEN', package.prompt)
        for value in (b'local-id', b'local-plan', b'file.txt', b'private'):
            self.assertNotIn(value, package.prompt)
        self.assertEqual(json.loads(package.prompt)['files'], {'new': None, 'readme': 'reference'})
        self.assertEqual(dict(package.files), {'readme': b'reference'})
        self.file.write_text('changed again')
        other = capture(self.repo, job)
        self.assertNotEqual(before.fingerprint, other.fingerprint)
        self.assertEqual(package, screen.prepare_edit(other, job))
        with self.assertRaises(Blocked):
            screen.prepare_edit(before, replace(job, task_id='different'))

    def test_selected_material_is_screened(self):
        self.file.write_bytes(SECRET)
        for job in (implementation(include_existing=('file.txt',)),
                    implementation(write_paths=('new',), context_paths=('file.txt',)),
                    implementation(write_paths=('.env',)),
                    implementation(write_paths=('new',), purpose=SECRET.decode())):
            before = capture(self.repo, job)
            with self.assertRaises(Blocked):
                screen.prepare_edit(before, job)
