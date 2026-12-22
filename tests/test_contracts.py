import unittest
from pathlib import Path

from crossreview.contracts import Blocked, Host, parse, schemas
from tests.cases import wire


class ContractTests(unittest.TestCase):
    def test_intent_and_scope(self):
        main = Host(Path('/repo'), 'request-1', 'main', False)
        child = Host(Path('/repo'), 'request-1', 'child', False)
        local_only = Host(Path('/repo'), 'request-1', 'main', True)
        self.assertEqual(parse('delegate', wire('delegate'), main).kind, 'delegate')
        for host in (child, local_only):
            with self.assertRaises(Blocked):
                parse('review', wire('task'), host)
        for extra in ({'approved': True}, {'provider': 'other'}, {'base': '--option'},
                      {'context_paths': ['../outside']}):
            with self.assertRaises(Blocked):
                parse('review', wire('task') | extra, main)
        for kind in ('ordinary', 'document', 'task', 'fix', 'branch'):
            self.assertEqual(parse('review', wire(kind), main).kind, kind)
        self.assertEqual(parse('review', wire('ordinary'),
                               Host(Path('/repo'), 'request-1', None, False)).kind, 'ordinary')
        task = parse('review', wire('task') | {'external_only': True,
                     'untracked_paths': ['draft.md']}, main)
        self.assertTrue(task.external_only)
        self.assertEqual(task.untracked_paths, ('draft.md',))
        self.assertEqual(dict(task.artifacts)['brief'], 'reviews/brief.md')
        with self.assertRaises(Blocked):
            parse('review', wire('task') | {'artifacts': {'report': '../private'}}, main)
        self.assertFalse(schemas()['review']['additionalProperties'])
