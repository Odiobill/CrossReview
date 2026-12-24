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

    def test_mixed_review_lists_binary_versions_and_only_sends_text(self):
        from hashlib import sha256
        old, new = b'\x00private old', b'\x00private new'
        (self.repo / 'gone.bin').write_bytes(old)
        (self.repo / 'changed.bin').write_bytes(old)
        (self.repo / '.gitattributes').write_text('*.bin diff\n')
        run(self.repo, 'add', '.')
        run(self.repo, 'commit', '-qm', 'before')
        base = resolve(self.repo, None).head
        (self.repo / 'gone.bin').unlink()
        (self.repo / 'changed.bin').write_bytes(new)
        for index in range(42):
            (self.repo / f'{index}.webp').write_bytes(b'RIFF\x00private capture')
        (self.repo / 'file.txt').write_text('correction\n')
        run(self.repo, 'add', '.')
        run(self.repo, 'commit', '-qm', 'after')
        for kind in ('ordinary', 'task', 'fix', 'branch'):
            job = replace(case(kind), base=base, head='HEAD', context_paths=())
            for role, name in job.artifacts:
                (self.repo / name).parent.mkdir(exist_ok=True)
                (self.repo / name).write_text('Binary files a/changed.bin and b/changed.bin differ\n')
            package = prepare(self.snapshot(job), job)
            prompt = json.loads(package.prompt)
            manifest = prompt['binary_changes']
            self.assertEqual(len(manifest), 44)
            self.assertEqual(manifest['changed.bin'], {
                'before': {'size': len(old), 'sha256': sha256(old).hexdigest(), 'mode': '100644'},
                'after': {'size': len(new), 'sha256': sha256(new).hexdigest(), 'mode': '100644'}})
            self.assertIsNone(manifest['gone.bin']['after'])
            self.assertIsNone(manifest['0.webp']['before'])
            self.assertIn('+correction', prompt['diff'])
            self.assertNotIn(b'private', package.prompt)
            self.assertNotIn(b'GIT binary patch', package.prompt)
            self.assertFalse(manifest.keys() & package.files.keys())
            self.assertEqual(set(prompt['before']) | set(prompt['files']), {'file.txt'})

    def test_binary_only_explicit_and_sensitive_material_still_block(self):
        (self.repo / 'capture').write_bytes(b'\x00private')
        run(self.repo, 'add', '.')
        run(self.repo, 'commit', '-qm', 'binary only')
        job = replace(self.job, context_paths=('file.txt',))
        with self.assertRaisesRegex(Blocked, 'unsupported_disclosure'):
            prepare(self.snapshot(job), job)
        (self.repo / 'file.txt').write_text('updated')
        run(self.repo, 'commit', '-qam', 'text too')
        (self.repo / 'patch').write_text('GIT binary patch\nliteral 100\n')
        for job in (replace(self.job, context_paths=('capture',)),
                    replace(self.job, artifact_paths=('capture',)),
                    replace(self.job, artifact_paths=('patch',)),
                    replace(self.job, kind='delegate')):
            with self.assertRaisesRegex(Blocked, 'unsupported_disclosure'):
                prepare(self.snapshot(job), job)
        (self.repo / '.env').write_bytes(b'\x00private')
        run(self.repo, 'add', '.env')
        run(self.repo, 'commit', '-qm', 'sensitive')
        with self.assertRaisesRegex(Blocked, 'required_disclosure_excluded'):
            prepare(self.snapshot(), self.job)

    def test_patch_in_text_only_report_is_blocked_but_mentions_are_allowed(self):
        report = self.repo / 'report.diff'
        job = replace(self.job, artifact_paths=(report.name,))
        report.write_text('Some commits include a GIT binary patch marker.\n')
        prepare(self.snapshot(job), job)
        patch = 'diff --git a/image b/image\r\nGIT binary patch\r\nliteral 100\r\n'
        for content in (patch, json.dumps({'diff': patch}), json.dumps(patch.splitlines()),
                        '-GIT binary patch\n-delta 24\n'):
            report.write_text(content)
            with self.subTest(content=content), self.assertRaisesRegex(Blocked, 'unsupported_disclosure'):
                prepare(self.snapshot(job), job)

    def test_binary_patch_in_json_line_array_is_blocked(self):
        (self.repo / 'file.txt').write_text('updated\n')
        (self.repo / 'image').write_bytes(b'\0synthetic pixels')
        run(self.repo, 'add', '.')
        run(self.repo, 'commit', '-qm', 'mixed')
        patch = run(self.repo, 'diff', '--binary', self.base, 'HEAD').decode().splitlines()
        self.assertIn('GIT binary patch', patch)
        job = replace(self.job, artifact_paths=('report.json',))
        for report in (patch, {'diff': patch}, {'report': json.dumps(patch)}):
            (self.repo / 'report.json').write_text(json.dumps(report, indent=2))
            with self.subTest(report=type(report)), self.assertRaisesRegex(Blocked, 'unsupported_disclosure'):
                prepare(self.snapshot(job), job)

    def test_large_binary_inventory_stops_before_turn(self):
        files = {f"{index:04}-" + "x" * 128: b'\0' for index in range(6000)}
        snap = replace(self.snapshot(), binary_paths=frozenset(files), diff=b'+text',
                       files=dict(files, code=b'text'), modes=dict.fromkeys(files, '100644'))
        with self.assertRaisesRegex(Blocked, 'disclosure_too_large'):
            prepare(snap, self.job)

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
