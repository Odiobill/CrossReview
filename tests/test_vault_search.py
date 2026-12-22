import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.vault_catalog import View
from crossreview.vault_paths import directory_id, identify
from crossreview.vault_search import read, scan, search
from tests.repos import make_repo


class VaultSearchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        root = identify(make_repo(base / 'vault'), make_repo(base / 'source'))
        self.path = root.path
        names = ['projects/atlas', 'projects/other', 'personal', 'shared']
        for name in names:
            (self.path / name).mkdir(parents=True)
        self.view = View(root, 1, 'projects/atlas', dict.fromkeys(names, True), None,
                         {name: directory_id(self.path / name) for name in names})
        self.now = '2026-12-20'
        self.query = {'query': 'staging'}
        self.request = {'collection': 'projects/atlas', 'name': 'staging.md'}
        self.live_body = 'Current staging procedure.\n'
        self.write('projects/atlas/staging.md', 'Staging', body=self.live_body)
        self.write('personal/staging.md', 'Staging')
        self.write('shared/retired.md', 'hidden-marker staging', 'deprecated')
        self.write('shared/draft.md', 'hidden-marker staging', 'draft')
        self.write('projects/other/staging.md', 'Staging')
        self.index = self.path / 'projects/atlas/index.md'

    def write(self, path, title, status='stable', body='Example only.\n'):
        (self.path / path).write_text(f'---\ntype: lesson\ntitle: {title}\nstatus: {status}\n---\n{body}')

    def test_rank_and_filter(self):
        result = search(self.view, self.query, self.now)
        self.assertEqual(result['matches'][0]['path'], 'projects/atlas/staging.md')
        self.assertFalse(result['incomplete'])
        self.assertNotIn('hidden-marker', str(result))
        self.assertNotIn('body', result['matches'][0])

    def test_no_index_dependency(self):
        self.index.write_text('obsolete')
        self.assertEqual(read(self.view, self.request, self.now)['body'], self.live_body)

    def test_scopes_and_new_files(self):
        self.assertEqual(len(search(self.view, self.query, self.now)['matches']), 2)
        self.assertEqual(len(search(self.view, dict(self.query, scope='all'), self.now)['matches']), 3)
        target = replace(self.view, target='projects/other')
        self.assertEqual(len(search(target, dict(self.query, scope='projects/other'), self.now)['matches']), 1)
        self.assertEqual(len(search(replace(self.view, project=None), self.query, self.now)['matches']), 1)
        self.write('shared/new.md', 'Staging')
        self.assertEqual(len(search(self.view, self.query, self.now)['matches']), 3)

    def test_inspection(self):
        (self.path / 'shared/unknown.md').write_text('hidden-marker')
        for name in ('draft.md', 'retired.md', 'unknown.md'):
            request = {'collection': 'shared', 'name': name}
            view = replace(self.view, target='shared')
            with self.assertRaises(Blocked):
                read(view, request, self.now)
            self.assertIn('hidden-marker', str(read(view, dict(request, inspect=True), self.now)))

    def test_unsafe_and_limits(self):
        (self.path / 'shared/bad.md').symlink_to(self.path / 'personal/staging.md')
        self.assertTrue(search(self.view, self.query, self.now)['incomplete'])
        with patch('crossreview.vault_search.MAX_ENTRIES', 1):
            self.assertTrue(scan(self.view, ['shared'], self.now)[1])
        with patch('crossreview.vault_search.MAX_BYTES', 1):
            self.assertTrue(scan(self.view, ['personal'], self.now)[1])

    def test_remaining_input_budget(self):
        sizes = [(self.path / name / 'staging.md').stat().st_size
                 for name in ('personal', 'projects/atlas')]
        from crossreview.vault_paths import _load_at
        with patch('crossreview.vault_search.MAX_BYTES', sizes[0] + sizes[1] - 1), \
                patch('crossreview.vault_search._load_at', wraps=_load_at) as loaded:
            records, incomplete = scan(self.view, ['personal', 'projects/atlas'], self.now)
        self.assertTrue(incomplete)
        self.assertEqual(len(records), 1)
        self.assertEqual([call.kwargs['max_bytes'] for call in loaded.call_args_list],
                         [sum(sizes) - 1, sizes[1] - 1])

    def test_failed_load_reserves_remaining_budget(self):
        with patch('crossreview.vault_search.MAX_BYTES', 100), \
                patch('crossreview.vault_search._load_at', side_effect=Blocked('unsafe-vault-path')) as loaded:
            records, incomplete = scan(self.view, ['personal', 'projects/atlas'], self.now)
        self.assertEqual(records, [])
        self.assertTrue(incomplete)
        self.assertEqual(loaded.call_count, 1)

    def test_pinned_directory_per_collection(self):
        from crossreview.vault_paths import _checkout_key
        for number in range(6):
            self.write(f'personal/note-{number}.md', 'Example')
        with patch('crossreview.vault_paths._checkout_key', wraps=_checkout_key) as git_identity:
            records, incomplete = scan(self.view, ['personal'], self.now)
        self.assertEqual(len(records), 7)
        self.assertFalse(incomplete)
        self.assertLessEqual(git_identity.call_count, 2)
