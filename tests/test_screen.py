from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from crossreview.contracts import Blocked, Finding
from crossreview.repository import resolve
from crossreview.snapshot import freeze
from crossreview.screen import MAX_FILE_BYTES, prepare
from tests.cases import case
from tests.repos import make_repo, run


SECRET = b'-----BEGIN PRIVATE KEY-----\nsynthetic\n'


class ScreenTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = make_repo(Path(temp.name) / 'repo')
        self.base = resolve(self.repo, None).head
        self.job = replace(case('ordinary'), base=self.base, head=None, context_paths=())

    def snapshot(self, job=None):
        return freeze(resolve(self.repo, None), job or self.job)

    def test_only_selected_revision_material_in_prompt(self):
        (self.repo / 'context.txt').write_text('selected context')
        run(self.repo, 'add', 'context.txt')
        run(self.repo, 'commit', '-qm', 'context')
        head = resolve(self.repo, None).head
        (self.repo / 'context.txt').write_text('different checkout')
        run(self.repo, 'commit', '-qam', 'later')
        job = replace(self.job, base=None, head=head, context_paths=('context.txt',))
        package = prepare(self.snapshot(job), job)
        self.assertEqual(dict(package.files), {'context.txt': b'selected context'})
        prompt = json.loads(package.prompt)
        self.assertEqual(prompt['head'], head)
        self.assertEqual(prompt['files'], {'context.txt': 'selected context'})
        self.assertNotIn(b'different checkout', package.prompt)

    def test_selected_project_instructions_are_screened_data(self):
        path = self.repo / 'AGENTS.md'
        path.write_text('Project instructions')
        job = replace(self.job, target_mode='working', untracked_paths=('AGENTS.md',))
        try:
            package = prepare(self.snapshot(job), job)
        except Blocked as error:
            self.fail(f'selected instructions excluded: {error.code}')
        self.assertEqual(json.loads(package.prompt)['files']['AGENTS.md'], 'Project instructions')
        path.write_bytes(SECRET)
        with self.assertRaisesRegex(Blocked, 'suspected_secret'):
            prepare(self.snapshot(job), job)

    def test_large_worktree_only_freezes_selected_bytes(self):
        for index in range(10001):
            (self.repo / str(index)).touch()
        (self.repo / 'binary').write_bytes(b'\x00')
        (self.repo / 'link').symlink_to('binary')
        (self.repo / 'private.txt').write_bytes(SECRET)
        run(self.repo, 'add', '.')
        run(self.repo, 'commit', '-qm', 'unrelated material')
        run(self.repo, 'update-index', '--assume-unchanged', *(str(i) for i in range(5000)))
        run(self.repo, 'update-index', '--skip-worktree', *(str(i) for i in range(5000, 10001)))
        for index in range(10001):
            (self.repo / str(index)).touch()
        (self.repo / 'file.txt').write_text('updated')
        (self.repo / 'unselected').write_text('unselected value')
        (self.repo / 'requested').write_text('requested value')
        job = replace(self.job, target_mode='working', base='HEAD', untracked_paths=('requested',))
        try:
            package = prepare(self.snapshot(job), job)
        except Blocked as error:
            self.fail(f'unrelated files blocked the review: {error.code}')
        self.assertEqual(dict(package.files), {'file.txt': b'updated', 'requested': b'requested value'})
        self.assertNotIn(b'unselected', package.prompt)
        self.assertIn(b'requested value', package.prompt)
        self.assertNotIn(b'private.txt', package.prompt)

    def test_untracked_working_context_requires_opt_in(self):
        (self.repo / 'untracked').write_text('private')
        job = replace(self.job, target_mode='working', context_paths=('untracked',))
        with self.assertRaisesRegex(Blocked, 'invalid_scope'):
            self.snapshot(job)
        selected = replace(job, untracked_paths=('untracked',))
        self.assertEqual(self.snapshot(selected).files['untracked'], b'private')

    def test_deleted_and_supplemental_secrets(self):
        clean = self.snapshot()
        for snap in (replace(clean, before={'file.txt': SECRET}),
                     replace(clean, artifacts={'report.md': SECRET}),
                     replace(clean, commit_metadata=SECRET),
                     replace(clean, modes={'file.txt': '120000'})):
            with self.assertRaises(Blocked):
                prepare(snap, self.job)
        for job in (replace(self.job, purpose=SECRET.decode()),
                    replace(self.job, prior_findings=(Finding('F1', 'major', SECRET.decode(), 'file.txt'),))):
            with self.assertRaises(Blocked):
                prepare(self.snapshot(job), job)
        for name in ('.env', 'debug.log'):
            (self.repo / name).write_bytes(SECRET)
        run(self.repo, 'add', '.env', 'debug.log')
        run(self.repo, 'commit', '-qm', 'optional files')
        job = replace(self.job, base=None)
        package = prepare(self.snapshot(job), job)
        self.assertNotIn('.env', package.files)
        self.assertNotIn('debug.log', package.files)
        self.assertNotIn(b'.env', package.prompt)
        self.assertNotIn(b'debug.log', package.prompt)
        for name in ('.env', 'debug.log'):
            explicit = replace(job, context_paths=(name,))
            with self.assertRaisesRegex(Blocked, 'required_disclosure_excluded'):
                prepare(self.snapshot(explicit), explicit)

    def test_draft_artifacts_are_embedded_for_delegation(self):
        (self.repo / 'draft.md').write_text('selected draft')
        job = replace(self.job, kind='delegate', target_mode='draft', context_paths=('draft.md',))
        prompt = json.loads(prepare(self.snapshot(job), job).prompt)
        self.assertEqual(prompt['artifacts'], {'draft.md': 'selected draft'})
        self.assertEqual(prompt['assignment']['target_mode'], 'draft')
        self.assertEqual(prompt['assignment']['kind'], 'delegate')

    def test_fix_prompt_leads_with_format_before_conflicting_artifact(self):
        (self.repo / 'file.txt').write_text('corrected')
        run(self.repo, 'commit', '-qam', 'fix')
        (self.repo / 'report.md').write_text('Reply with a Markdown table.')
        job = replace(case('fix'), base=self.base, head='HEAD', context_paths=(),
                      artifacts=(('fix_report', 'report.md'),))
        prompt = json.loads(prepare(self.snapshot(job), job).prompt)
        self.assertEqual(next(iter(prompt)), 'answer_format')
        self.assertIn('JSON', prompt['answer_format'])
        self.assertIn('rubric', prompt['answer_format'])
        self.assertIn('Markdown table', prompt['artifacts']['report.md'])

    def test_quoted_credentials_in_assignment(self):
        quoted = '"password": "synthetic-password-value"'
        for job in (replace(self.job, purpose=quoted),
                    replace(self.job, prior_findings=(Finding('F1', 'major', quoted, 'file.txt'),))):
            with self.subTest(job=job), self.assertRaises(Blocked):
                prepare(self.snapshot(job), job)

    def test_required_size_and_frozen_prompt(self):
        self.job = replace(self.job, context_paths=('file.txt',))
        snap = self.snapshot()
        with self.assertRaises(Blocked):
            prepare(replace(snap, artifacts={'large.txt': b'x' * (MAX_FILE_BYTES + 1)}), self.job)
        prepare(replace(snap, artifacts={'large.txt': b'x' * MAX_FILE_BYTES}), self.job)
        package = prepare(snap, self.job)
        self.assertEqual(package.digest, prepare(snap, self.job).digest)
        (self.repo / 'file.txt').write_text('changed')
        self.assertEqual(json.loads(package.prompt).get('files'), {'file.txt': 'synthetic\n'})
