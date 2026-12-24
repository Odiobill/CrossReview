import unittest
from dataclasses import replace
from pathlib import Path

from crossreview.contracts import Blocked, Host, parse, schemas
from tests.cases import edit_wire, wire


class ContractTests(unittest.TestCase):
    def test_controller_investigation_only(self):
        main = Host(Path('/repo'), 'request-1', 'main', False)
        args = wire('delegate') | dict(origin='controller')
        for mode in ('working', 'committed'):
            with self.subTest(mode=mode):
                job = parse('delegate', dict(args, target_mode=mode), main)
                self.assertEqual(job.origin, 'controller')
        for host in (replace(main, role='child'), replace(main, role='other'), replace(main, local_only=True)):
            with self.assertRaises(Blocked):
                parse('delegate', args, host)
        for tool, invalid in (('review', wire('ordinary') | dict(origin='controller')),
                              ('delegate', edit_wire() | dict(origin='controller')),
                              ('delegate', dict(args, origin='workflow', run='r', gate='g', round=0))):
            with self.assertRaises(Blocked):
                parse(tool, invalid, main)
        for key, value in dict(target_mode='draft', run='r', gate='g', round=0, task_id='t',
                               plan='p', write_paths=[], include_existing=[]).items():
            with self.subTest(key=key), self.assertRaises(Blocked):
                parse('delegate', args | {key: value}, main)
        draft = parse('delegate', dict(args, origin='user', target_mode='draft'), main)
        self.assertEqual(draft.target_mode, 'draft')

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
