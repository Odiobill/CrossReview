from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from crossreview.contracts import Blocked, Host, REVIEW_KINDS, parse
from crossreview.provider import personal_status
from crossreview.service import Service
from crossreview.state import Store
from tests.cases import case, edit_wire, implementation, wire
from tests.fakes import Decisions, Provider
from tests.repos import make_repo


class ImplementContractTests(unittest.TestCase):
    host = Host(Path('/repo'), None, 'main', False)

    def test_implementation_only(self):
        self.assertEqual(implementation().write_paths, ('file.txt',))
        self.assertTrue(implementation().external_only)
        job = parse('delegate', edit_wire() | dict(plan='Release', worktree_id='w',
                    context_paths=['read'], include_existing=['file.txt'], external_only=True),
                    replace(self.host, role=None))
        self.assertEqual((job.plan, job.worktree_id, job.context_paths, job.include_existing),
                         ('Release', 'w', ('read',), ('file.txt',)))
        with self.assertRaises(Blocked):
            parse('review', edit_wire(), self.host)
        for kind in (*REVIEW_KINDS, 'delegate'):
            tool = 'delegate' if kind == 'delegate' else 'review'
            for key, value in dict(task_id='t', plan='p', write_paths=[], include_existing=[]).items():
                with self.subTest(kind=kind, key=key), self.assertRaises(Blocked):
                    parse(tool, wire(kind) | {key: value}, self.host)

    def test_required_and_unused(self):
        for key in edit_wire():
            args = edit_wire()
            del args[key]
            with self.subTest(key=key), self.assertRaises(Blocked):
                parse('delegate', args, self.host)
        for key, value in dict(criteria=[], purpose=' ', deliverable=' ', task_id=' ', plan=' ',
                               origin='workflow', write_paths=[], include_existing=True,
                               base='HEAD', head='HEAD', run='r', gate='g', round=0,
                               external_only=False, untracked_paths=[], artifact_paths=[],
                               artifacts={}, prior_findings=[], selected_ids=[]).items():
            with self.subTest(key=key), self.assertRaises(Blocked):
                parse('delegate', edit_wire() | {key: value}, self.host)
        for mode in ('committed', 'draft'):
            with self.assertRaises(Blocked):
                parse('delegate', edit_wire() | dict(target_mode=mode), self.host)
        for host in (replace(self.host, role='child'), replace(self.host, local_only=True),
                     replace(self.host, role='other')):
            with self.assertRaises(Blocked):
                parse('delegate', edit_wire(), host)

    def test_user_directed_edits_only(self):
        for origin in ('controller', 'workflow'):
            for plan in ({}, dict(plan='pl_' + 'a' * 32)):
                with self.subTest(origin=origin, plan=plan), self.assertRaises(Blocked):
                    parse('delegate', edit_wire() | plan | dict(origin=origin), self.host)

    def test_exact_paths(self):
        for name in ('', '.', 'a//b', './a', 'a/./b', '../file', '/file', 'dir/', '.git/config',
                     'a/.GIT/config', '*.py', 'f?le', '[a]', 'a\\b', 'x\ny', 'x\x00y'):
            for key in ('write_paths', 'context_paths'):
                with self.subTest(key=key, name=name), self.assertRaises(Blocked):
                    parse('delegate', edit_wire() | {key: [name]}, self.host)
        for extra in (dict(write_paths=['x', 'x']), dict(context_paths=['x', 'x']),
                      dict(context_paths=['file.txt']), dict(include_existing=['x']),
                      dict(include_existing=['file.txt'] * 2), dict(context_paths=['file.txt/y']),
                      dict(write_paths=['x', 'x/y'])):
            with self.subTest(extra=extra), self.assertRaises(Blocked):
                parse('delegate', edit_wire() | extra, self.host)

    def test_not_dispatched_as_read(self):
        with TemporaryDirectory() as temp:
            host = replace(self.host, primary=make_repo(Path(temp) / 'repo'))
            provider = Provider()
            service = Service(Store(Path(temp) / 'private/state'), provider)
            provider.status = personal_status()
            self.assertEqual(service.manage(host, 'enable', Decisions('accept'))['grant'], 'enabled')
            ask = Decisions('decline')
            result = service.execute(host, implementation(), ask, Event())
            self.assertEqual(ask.forms[0].scopes, ('implementation',))
            self.assertIn('declined', result.limitations)
            self.assertEqual((result.state, result.route), ('unavailable', 'none'))
            for job in (implementation(external_only=False), implementation(criteria=()),
                        implementation(write_paths=('../bad',)), implementation(origin='workflow'),
                        replace(case('ordinary'), plan='plan')):
                result = service.execute(host, job, self.fail, Event())
                self.assertEqual(result.route, 'none')
                self.assertIn('invalid_implementation', result.limitations)
            self.assertEqual(provider.prompt_count, 0)
