from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from threading import Event
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.vault import Vault
from crossreview.vault_paths import publish
from tests.vault_cases import VaultCase


class VaultTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.left = Vault(self.store, self.ledger)
        self.right = Vault(self.other.store, self.other.ledger)
        self.folder = self.root / 'shared'
        self.folder.mkdir()
        self.note = self.folder / 'Café.md'
        self.index = self.folder / 'index.md'
        result = self.control('connect', path=str(self.root))
        self.identity = result['unadopted']['shared']
        self.gen = self.control('adopt', collection='shared', identity=self.identity, listing=True)['generation']
        self.target = dict(generation=self.gen, collection='shared', name=self.note.name)
        self.create = dict(self.target, action='save', expected='absent', evidence='Confirmed by owner',
                           fields=dict(type='fact', title='Café hours', description='Opening'),
                           body='SyntheticSignal at dawn')

    def find(self):
        return self.right.execute(self.host, dict(action='search', query='SyntheticSignal'))

    def update(self, saved, **kw):
        return dict(self.target, action='save', fields={}, expected=saved['digest'], **kw)

    def retire_current(self):
        saved = self.left.execute(self.host, self.create)
        retired = self.right.execute(self.host, dict(self.target, action='retire', expected=saved['digest']))
        self.assertEqual(retired['outcome'], 'retired')
        self.assertNotIn('Café', self.index.read_text())
        self.revive = self.update(retired, edit=dict(old='dawn', new='noon'))

    def test_same_day_expiry_and_verification(self):
        with patch('crossreview.vault.datetime') as clock, \
                patch('crossreview.vault_catalog.datetime', clock):
            clock.now.return_value = datetime(2030, 1, 1, 8, tzinfo=timezone.utc)
            self.left.execute(self.host, self.create)
            self.assertNotIn('stale: revalidate', self.index.read_text())
            self.note.write_text(self.note.read_text().replace(
                '---\n', '---\nstale_after: "2030-01-01T09:00:00Z"\nverified: "2030-01-01T09:00:00Z"\n', 1))
            clock.now.return_value = datetime(2030, 1, 1, 15, tzinfo=timezone.utc)
            self.assertEqual(self.find()['matches'][0]['freshness'], 'revalidate')
            self.assertIn('repair_needed', self.left.execute(self.host, dict(action='status'))['issues'])
            digest = sha256(self.note.read_bytes()).hexdigest()
            saved = self.left.execute(self.host, self.update(dict(digest=digest), edit=dict(old='dawn', new='noon')))
            self.assertEqual(saved['outcome'], 'updated')
            self.assertIn('2030-01-01T15:00:00', self.note.read_text())
            self.assertIn('Basis (2030-01-01):', self.note.read_text())
            self.assertIn('stale: revalidate', self.index.read_text())
            retired = self.left.execute(self.host, dict(self.target, action='retire', expected=saved['digest']))
            self.assertEqual(retired['outcome'], 'retired')

    def test_non_utf8_neighbor_name(self):
        (self.folder / '\udcff.md').write_text('---\ntype: fact\n---\nOther')
        saved = self.left.execute(self.host, self.create)
        self.assertEqual((saved['outcome'], saved['listing']), ('created', 'repaired'))
        self.assertEqual(self.left.execute(self.host, dict(action='status'))['issues'], [])

    def test_malformed_neighbors(self):
        for i, value in enumerate((r'"\ud800"', '[' * 60000 + '0' + ']' * 60000)):
            with self.subTest(case=i):
                neighbor = self.folder / 'other.md'
                neighbor.write_text('---\ntype: fact\ntitle: ' + value + '\n---\nOther')
                fields = dict(self.create['fields'], title=f'Valid {i}')
                saved = self.left.execute(self.host, dict(self.create, fields=fields, name=f'valid{i}.md'))
                self.assertEqual((saved['outcome'], saved['listing']), ('created', 'repaired'))
                self.assertIn(fields['title'], self.index.read_text())
                self.assertNotIn('other.md', self.index.read_text())
                self.assertEqual(self.left.execute(self.host, dict(action='status'))['issues'], [])

    def test_stale_writer(self):
        saved = self.left.execute(self.host, self.create)
        self.old_update = self.update(saved, edit=dict(old='dawn', new='noon'))
        self.manual_edit = self.note.read_bytes() + b'manual edit'
        self.note.write_bytes(self.manual_edit)
        with self.assertRaisesRegex(Blocked, "conflict"):
            self.right.execute(self.host, self.old_update)
        self.assertEqual(self.note.read_bytes(), self.manual_edit)

    def test_relearn(self):
        self.retire_current()
        self.assertEqual(self.find()["matches"], [])
        with self.assertRaisesRegex(Blocked, "new_evidence_required"):
            self.left.execute(self.host, self.revive)
        with self.assertRaisesRegex(Blocked, "new_evidence_required"):
            self.left.execute(self.host, dict(self.revive, evidence=self.create['evidence']))
        saved = self.left.execute(self.host, dict(self.revive, evidence="New owner instruction today"))
        self.assertEqual(saved["outcome"], "relearned")
        self.assertEqual(len(self.find()["matches"]), 1)
        self.assertIn('noon', self.note.read_text())
        self.assertRegex(self.note.read_text(), r'Basis \(\d{4}-\d\d-\d\d\): New owner instruction today')
        self.assertIn('Café', self.index.read_text())

    def test_session_redirection_and_ambiguity(self):
        self.retire_current()
        right = Vault(self.other.store, self.other.ledger)
        other = dict(self.create, name='later.md', fields=dict(self.create['fields'], title='CAFÉ  HOURS'))
        del other['evidence']
        with self.assertRaisesRegex(Blocked, 'invalid_arguments'):
            right.execute(self.host, other)
        other['evidence'] = 'Verified again'
        found = right.execute(self.host, other)
        self.assertEqual(found['outcome'], 'retired_match')
        self.assertEqual(found['digest'], self.revive['expected'])
        self.assertEqual(found['path'], 'shared/Café.md')
        self.assertFalse((self.folder / 'later.md').exists())
        (self.folder / 'second.md').write_bytes(self.note.read_bytes())
        with self.assertRaisesRegex(Blocked, 'conflict'):
            right.execute(self.host, other)

    def test_size_limits(self):
        self.index.write_bytes(b'custom')
        huge = 'x' * 131072
        with self.assertRaisesRegex(Blocked, 'note_too_large'):
            self.left.execute(self.host, dict(self.create, body=huge))
        self.assertFalse(self.note.exists())
        self.assertEqual(self.index.read_bytes(), b'custom')
        saved = self.left.execute(self.host, self.create)
        before = self.note.read_bytes(), self.index.read_bytes()
        with self.assertRaisesRegex(Blocked, 'note_too_large'):
            self.right.execute(self.host, self.update(saved, edit=dict(old='dawn', new=huge)))
        self.assertEqual(before, (self.note.read_bytes(), self.index.read_bytes()))

    def test_one_winner_and_duplicate_checks(self):
        def attempt(service):
            try:
                return service.execute(self.host, self.create)['outcome']
            except Blocked as exc:
                return exc.code

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(attempt, (self.left, self.right)), ['created', 'conflict'])
        for args in [dict(self.create, name='other.md'),
                     dict(self.create, name='CAFÉ.md', fields=dict(self.create['fields'], title='Other'))]:
            with self.assertRaisesRegex(Blocked, 'conflict'):
                self.left.execute(self.host, args)
        with patch('crossreview.vault_search.MAX_ENTRIES', 0), self.assertRaises(Blocked):
            self.left.execute(self.host, dict(self.create, name='another.md'))

    def test_handwritten_edit_and_detach(self):
        self.note.write_text('---\ntype: fact\ncustom: keep\n---\ndawn dawn\n')
        record = self.right.execute(self.host, dict(self.target, action='read'))
        with self.assertRaises(Blocked):
            self.left.execute(self.host, self.update(record, edit=dict(old='dawn', new='night')))
        result = self.left.execute(self.host, self.update(record, edit=dict(old='dawn dawn', new='night')))
        self.assertEqual(result['outcome'], 'updated')
        self.assertIn('custom: keep', self.note.read_text())
        self.assertTrue(self.note.read_text().endswith('night\n'))
        detached = self.control('detach', collection='shared', identity=self.identity)
        with self.assertRaisesRegex(Blocked, 'stale_generation'):
            self.right.execute(self.host, self.update(result))
        with self.assertRaisesRegex(Blocked, 'adoption_required'):
            self.right.execute(self.host, dict(self.update(result), generation=detached['generation']))

    def test_repair_after_index_failure(self):
        with patch('crossreview.vault_index.publish', side_effect=Blocked('conflict')):
            saved = self.left.execute(self.host, self.create)
        self.assertEqual(saved['listing'], 'repair_needed')
        self.assertIn('repair_needed', self.control('status')['issues'])
        self.assertFalse(self.index.exists())
        self.assertEqual(self.find()['matches'][0]['digest'], saved['digest'])
        stamp = self.note.stat().st_ino
        retry = self.right.execute(self.host, self.update(saved))
        self.assertEqual((retry['outcome'], retry['listing']), ('unchanged', 'repaired'))
        self.assertEqual(self.note.stat().st_ino, stamp)
        self.assertFalse(self.control('status')['issues'])
        self.index.write_text('manual')
        self.assertEqual(self.left.execute(self.host, self.update(saved))['listing'], 'repair_needed')
        self.assertEqual(self.index.read_text(), 'manual')

    def test_cancel_before_and_after_publication(self):
        event = Event()
        event.set()
        with self.assertRaisesRegex(Blocked, 'cancelled'):
            self.left.execute(self.host, self.create, event)
        self.assertFalse(self.note.exists())
        event.clear()

        def interrupt(*args):
            publish(*args)
            event.set()

        with patch('crossreview.vault.publish', interrupt):
            saved = self.left.execute(self.host, self.create, event)
        self.assertEqual(saved['listing'], 'repair_needed')
        self.assertEqual(saved['digest'], sha256(self.note.read_bytes()).hexdigest())
        self.assertFalse(self.index.exists())

    def test_privacy_and_missing_root(self):
        with self.assertRaisesRegex(Blocked, 'child_controller'):
            self.left.execute(replace(self.host, role='child'), self.create)
        with self.assertRaisesRegex(Blocked, 'suspected_secret'):
            self.left.execute(self.host, dict(self.create, collection='personal', body='password=abcdefghijk'))
        self.assertFalse((self.root / 'personal').exists())
        before = {p: p.read_bytes() for root in (self.host.primary, self.root / '.git')
                  for p in root.rglob('*') if p.is_file()}
        self.left.execute(self.host, self.create)
        self.assertEqual(before, {p: p.read_bytes() for root in (self.host.primary, self.root / '.git')
                                  for p in root.rglob('*') if p.is_file()})
        for path in self.store.path.parent.iterdir():
            if path.is_file():
                self.assertNotIn(b'SyntheticSignal', path.read_bytes())
        self.root.rename(self.base / 'gone')
        self.assertTrue(self.left.connected())
        self.assertIn('vault_changed', self.right.execute(self.host, dict(action='status'))['issues'])
        self.right.execute(self.host, dict(action='disconnect', generation=self.gen))
        self.assertFalse(self.left.connected())

    def test_existing_decomposed_filename(self):
        original = self.folder / 'Cafe\u0301.md'
        original.write_text('---\ntype: fact\ntitle: Café hours\n---\ndawn\n')
        target = dict(self.target, name=original.name)
        record = self.right.execute(self.host, dict(target, action='read'))
        self.assertEqual(record['name'], original.name)
        updated = self.left.execute(self.host, dict(target, action='save', expected=record['digest'],
                                                    fields={}, edit=dict(old='dawn', new='noon')))
        self.assertIn('noon', original.read_text())
        self.right.execute(self.host, dict(target, action='retire', expected=updated['digest']))
        match = self.left.execute(self.host, self.create)
        self.assertEqual(match['name'], original.name)
        revived = self.right.execute(self.host, dict(target, action='save', expected=match['digest'],
                                                     fields={}, evidence='Confirmed at noon'))
        self.assertEqual(revived['outcome'], 'relearned')
        self.assertEqual(revived['path'], 'shared/' + original.name)
        self.assertIn('Confirmed at noon', original.read_text())
        self.assertFalse(self.note.exists())

    def test_relearn_blocks_new_normalized_collision(self):
        self.retire_current()
        sibling = self.folder / 'Cafe\u0301.md'
        sibling.write_text('---\ntype: fact\ntitle: Different title\n---\nmanual\n')
        with self.assertRaisesRegex(Blocked, 'conflict'):
            self.right.execute(self.host, dict(self.revive, evidence='New owner instruction today'))
        self.assertEqual(self.find()['matches'], [])
