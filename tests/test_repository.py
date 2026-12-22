import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.repository import registered, resolve
from tests.repos import link, make_repo, run


class RepositoryTest(unittest.TestCase):
    def test_link_vs_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            A = make_repo(parent / 'A')
            B = link(A, parent / 'B')
            C = parent / 'C'
            run(parent, 'clone', '--local', str(A), str(C))
            a, b, c = [resolve(p, None) for p in (A, B, C)]
            self.assertEqual(resolve(A, b.worktree_id).root, B)
            self.assertEqual(a.key, b.key)
            self.assertNotEqual(a.key, c.key)
            self.assertEqual(registered(A), {a.worktree_id: A, b.worktree_id: B})
            for target in (c.worktree_id, 'unknown', str(C)):
                with self.assertRaises(Blocked):
                    resolve(A, target)
            extra = parent / 'extra'
            extra.mkdir()
            with self.assertRaises(Blocked):
                resolve(extra, None)
            run(A, '-c', 'protocol.file.allow=always', 'submodule', 'add', str(C), 'nested')
            nested = resolve(A / 'nested', None)
            self.assertNotEqual(a.key, nested.key)
            with self.assertRaises(Blocked):
                resolve(A, nested.worktree_id)
            with patch.dict('os.environ', {'GIT_DIR': str(C / '.git'), 'GIT_WORK_TREE': str(C)}):
                self.assertEqual(resolve(A, None).key, a.key)
            A.rename(parent / 'old')
            make_repo(A)
            self.assertNotEqual(resolve(A, None).key, a.key)
