"""Plan applicability on synthetic primary and linked checkouts."""

from dataclasses import replace
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from crossreview.contracts import Blocked, Host
from crossreview.plans import PlanTerms, target
from crossreview.provider import personal_destination, personal_status
from crossreview.repository import resolve
from crossreview.service import Service
from crossreview.state import Store
from tests.fakes import Decisions, Provider
from tests.repos import link, make_repo, run


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = make_repo(self.home / 'repo')
        self.repo = resolve(self.root, None)
        self.terms = PlanTerms('Checkout', 'Shipping only, exclude billing', 'Shipping tests pass')

    def test_terms(self):
        root, repo = self.root, self.repo
        target(repo, self.terms)
        for field in ('name', 'scope', 'completion', 'document'):
            for bad in (42, '', '   ', 'x\t', 'a\nb', 'x\x7f', 'a\u202eb', 'x' * 8192,
                        'password=secretvalue'):
                with self.subTest(field=field, bad=str(bad)[:12]), self.assertRaises(Blocked):
                    target(repo, replace(self.terms, **{field: bad}))
        (root / 'docs').mkdir()
        path = root / 'docs/plan.md'
        path.write_text('[ ] Shipping')
        (root / 'alias').symlink_to('docs')
        (root / 'alias.md').symlink_to(path)
        (root / '.env').touch()
        for bad in ('missing', '.git/HEAD', 'docs', '../repo/file.txt', '.env', './file.txt',
                    'docs//plan.md', 'alias/plan.md', 'alias.md', str(path)):
            with self.subTest(document=bad), self.assertRaises(Blocked):
                target(repo, replace(self.terms, document=bad))
        terms = replace(self.terms, document='docs/plan.md')
        original = target(repo, terms)
        path.write_text('[x] Shipping')
        self.assertEqual(original, target(repo, terms))
        path.unlink()
        with self.assertRaises(Blocked):
            target(repo, terms)

    def test_checkout_binding(self):
        root, terms = self.root, self.terms
        run(root, 'branch', '-m', 'shipping')
        approved = target(self.repo, terms)
        self.assertEqual(approved.ref, 'refs/heads/shipping')

        def check(binding, path=root):
            binding.require_match(target(resolve(path, None), terms))

        check(approved)
        run(root, 'checkout', '-qb', 'different')
        with self.assertRaises(Blocked):
            check(approved)
        run(root, 'checkout', '-q', 'shipping')
        run(root, 'commit', '-qm', 'next', '--allow-empty')
        check(approved)
        clone = self.home / 'clone'
        run(root, 'clone', '-q', '--local', '.', str(clone))
        with self.assertRaises(Blocked):
            check(approved, clone)
        run(root, 'checkout', '-q', '--detach')
        with self.assertRaises(Blocked):
            check(approved)
        detached = target(resolve(root, None), terms)
        self.assertIsNone(detached.ref)
        run(root, 'commit', '-qm', 'next', '--allow-empty')
        check(detached)
        unrelated = run(root, 'commit-tree', 'HEAD^{tree}', '-m', 'unrelated').decode().strip()
        run(root, 'checkout', '-q', '--detach', unrelated)
        with self.assertRaises(Blocked):
            check(detached)
        run(root, 'checkout', '-q', 'shipping')
        run(root, 'reset', '-q', '--hard', unrelated)
        with self.assertRaises(Blocked):
            check(approved)
        # Local grafts can claim a history link that is absent from both commits.
        (root / '.git/info/grafts').write_text(f'{unrelated} {approved.head}\n')
        with self.assertRaises(Blocked):
            check(approved)

    def test_checkout_binding_replacement(self):
        root = link(self.root, self.home / 'linked')
        repo = resolve(root, None)
        store = Store(self.home / 'private/state')
        provider = Provider()
        provider.status = personal_status()
        service = Service(store, provider)
        plans = service.plans
        terms = replace(self.terms, document='file.txt')
        host = Host(self.root, None, 'main', False)
        plan_id = service.authorize_plan(host, terms, 'first', repo.worktree_id,
                                         Decisions('accept'), Event())['plan_id']
        edit = store.edit_status(repo.key, personal_destination())
        admin = Path(run(root, 'rev-parse', '--absolute-git-dir').decode().strip())
        for directory in (root, admin):
            with self.subTest(directory=directory), store.transaction() as con:
                plans.require_current(con, repo, plan_id, edit)
                backup = self.home / 'saved'
                directory.rename(backup)
                plans.require_active(con, plan_id, edit)
                shutil.copytree(backup, directory)
                replaced = resolve(root, None)
                self.assertEqual(repo, replaced)
                with self.assertRaises(Blocked):
                    plans.require_current(con, replaced, plan_id, edit)
                shutil.rmtree(directory)
                backup.rename(directory)
        (root / 'file.txt').unlink()
        with store.transaction() as con, self.assertRaises(Blocked):
            plans.require_current(con, repo, plan_id, edit)
        paused = service.ledger.plan_status(self.repo, plan_id)
        self.assertEqual((paused['state'], paused['applicable'], paused['reason']),
                         ('active', False, 'plan_document_unavailable'))
        (root / 'file.txt').write_text('progress')
        self.assertTrue(service.ledger.plan_status(self.repo, plan_id)['applicable'])

    def test_unencodable_history_inputs(self):
        service = Service(Store(self.home / 'private/state'), Provider())
        for args in (dict(cursor='\ud800'), dict(plan_id='\ud800')):
            with self.subTest(args=args), self.assertRaises(Blocked):
                service.ledger.plan_status(self.repo, **args)
