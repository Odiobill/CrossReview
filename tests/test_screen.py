from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from crossreview.contracts import Blocked, Finding
from crossreview.repository import resolve
from crossreview.snapshot import freeze
from crossreview.screen import MAX_FILE_BYTES, _hash, _json, prepare, materialize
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
        self.assertIn('file.txt', package.files)
        self.assertEqual(package.manifest['excluded'], {'.env': 'sensitive_path', 'debug.log': 'sensitive_path'})
        self.assertNotIn(b'.env', package.prompt)
        self.assertNotIn(b'debug.log', package.prompt)
        self.assertEqual(json.loads(package.prompt)['manifest']['excluded'], {'sensitive_path': 2})

    def test_passive_context_only(self):
        excluded = ('.Agents/rules.md', '.agent/rules.md', '_agents/rules.md',
                    '_AGENT/rules.md', 'AGENTS.md', 'gemini.MD')
        included = ('docs/AGENTS.md', 'src/.agents/example.txt', 'docs/guide.md')
        for name in (*excluded, *included):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('synthetic context')
        run(self.repo, 'add', *excluded, *included)
        run(self.repo, 'commit', '-qm', 'optional files')
        job = replace(self.job, base=None)
        snapshot = self.snapshot(job)
        package = prepare(snapshot, job)
        self.assertEqual(package.manifest['excluded'],
                         dict.fromkeys(excluded, 'provider_customization'))
        self.assertEqual(json.loads(package.prompt)['manifest']['excluded'],
                         {'provider_customization': len(excluded)})
        for name in excluded:
            self.assertNotIn(name, package.files)
            self.assertNotIn(json.dumps(name).encode(), package.prompt)
            for field in ('files', 'before', 'artifacts'):
                with self.subTest(name=name, field=field), self.assertRaisesRegex(
                        Blocked, 'required_disclosure_excluded'):
                    prepare(replace(snapshot, **{field: {name: b'context'}}), job)
            explicit = replace(job, context_paths=(name,))
            with self.assertRaisesRegex(Blocked, 'required_disclosure_excluded'):
                prepare(self.snapshot(explicit), explicit)
        for name in included:
            self.assertIn(name, package.files)

    def test_staging_rechecks_customization_paths(self):
        package = prepare(self.snapshot(), self.job)
        files = {**package.files, 'AGENTS.md': b'context'}
        manifest = {**package.manifest, 'files': {name: _hash(data) for name, data in files.items()}}
        digest = _hash(_json({'prompt': _hash(package.prompt), 'manifest': manifest,
                              'diff': package.diff_digest}))
        forged = replace(package, files=files, manifest=manifest, digest=digest)
        with self.assertRaisesRegex(Blocked, 'required_disclosure_excluded'):
            materialize(forged, self.repo.parent / 'view')
        self.assertFalse((self.repo.parent / 'view').exists())

    def test_quoted_credentials_in_assignment(self):
        quoted = '"password": "synthetic-password-value"'
        for job in (replace(self.job, purpose=quoted),
                    replace(self.job, prior_findings=(Finding('F1', 'major', quoted, 'file.txt'),))):
            with self.subTest(job=job), self.assertRaises(Blocked):
                prepare(self.snapshot(job), job)

    def test_required_size_and_frozen_tree(self):
        snap = self.snapshot()
        with self.assertRaises(Blocked):
            prepare(replace(snap, artifacts={'large.txt': b'x' * (MAX_FILE_BYTES + 1)}), self.job)
        prepare(replace(snap, artifacts={'large.txt': b'x' * MAX_FILE_BYTES}), self.job)
        package = prepare(snap, self.job)
        self.assertEqual(package.digest, prepare(snap, self.job).digest)
        (self.repo / 'file.txt').write_text('changed')
        view = materialize(package, self.repo.parent / 'view')
        self.assertEqual((view / 'file.txt').read_bytes(), b'synthetic\n')
