import unittest

from crossreview.contracts import Blocked
from crossreview.vault_contract import SCHEMA, validate


class VaultContractTests(unittest.TestCase):
    create = {'action': 'save', 'generation': 1, 'collection': 'current',
              'name': 'Convention.md', 'expected': 'absent',
              'fields': {'type': 'fact', 'title': 'Convention', 'description': 'A fact'},
              'body': 'A fact.', 'evidence': 'User stated it.'}
    digest = 'a' * 64

    def assert_invalid(self, args):
        with self.assertRaisesRegex(Blocked, 'invalid_arguments'):
            validate(args)

    def test_contract(self):
        self.assertEqual(validate({'action': 'status'}), {'action': 'status'})
        self.assertEqual(validate(self.create)['expected'], 'absent')
        for bad in (dict(self.create, generation=True), dict(self.create, generation=2**53), dict(self.create, path='/tmp/x'),
                    {'action': 'read', 'name': '../x.md'}, {'action': 'enable'},
                    {'action': 'disconnect', 'generation': 2, 'accepted': True}):
            self.assert_invalid(bad)

    def test_actions(self):
        examples = [
            ({'action': 'status'}, {'generation': 0}),
            ({'action': 'connect', 'generation': 0, 'path': '/tmp/vault'}, {'path': 'vault'}),
            ({'action': 'disconnect', 'generation': 0}, {'path': '/tmp/vault'}),
            ({'action': 'adopt', 'generation': 0, 'collection': 'projects/Città nuova', 'identity': self.digest, 'listing': True}, {'listing': 1}),
            ({'action': 'detach', 'generation': 0, 'collection': 'personal', 'identity': self.digest}, {'identity': 'bad'}),
            ({'action': 'bind', 'generation': 0, 'collection': 'projects/X'}, {'collection': 'personal'}),
            ({'action': 'search', 'query': 'fact'}, {'scope': 'unknown'}),
            ({'action': 'read', 'generation': 0, 'collection': 'personal', 'name': 'Città nuova.md'}, {'inspect': 'yes'}),
            ({'action': 'retire', 'generation': 0, 'collection': 'personal', 'name': 'A.md', 'expected': self.digest}, {'expected': 'absent'}),
            (self.create, {'evidence': ''}),
        ]
        for good, changes in examples:
            with self.subTest(action=good['action']):
                validate(good)
                self.assert_invalid(dict(good, **changes))
                if good['action'] not in ('status', 'search'):
                    self.assert_invalid({key: value for key, value in good.items() if key != 'generation'})
        self.assertEqual(set(SCHEMA['properties']['action']['enum']), {good['action'] for good, _ in examples})

    def test_defaults_and_copy(self):
        self.assertEqual(validate({'action': 'search', 'query': 'fact'}), {'action': 'search', 'query': 'fact', 'scope': 'current'})
        normalized = validate(self.create)
        normalized['fields']['title'] = 'Changed'
        self.assertEqual(self.create['fields']['title'], 'Convention')

    def test_names_and_scopes(self):
        for name in ('index.md', 'log.md', '.hidden.md', '../A.md', 'a\\b.md', 'a\n.md', 'e\u0301.md', 'a.txt', '.md'):
            self.assert_invalid(dict(self.create, name=name))
        for collection in ('projects/../x', 'projects/.hidden', 'projects/e\u0301', 'projects/a\\b', 'all'):
            self.assert_invalid(dict(self.create, collection=collection))

    def test_single_line_unicode_separators(self):
        for separator in ('\u0085', '\u2028', '\u2029'):
            with self.subTest(separator=repr(separator)):
                for field, value in (('title', f'First{separator}Second'),
                                     ('tags', [f'First{separator}Second'])):
                    self.assert_invalid(dict(self.create, fields=dict(self.create['fields'], **{field: value})))

    def test_save_shape_and_bounds(self):
        for changes in ({'body': 'é' * 65537}, {'fields': {}}, {'fields': dict(self.create['fields'], title='é' * 129)},
                        {'fields': dict(self.create['fields'], type='a\nb')}, {'fields': dict(self.create['fields'], status='deprecated')},
                        {'fields': dict(self.create['fields'], tags=['a'] * 17)}, {'fields': dict(self.create['fields'], stale_after='2026-02-30')},
                        {'fields': dict(self.create['fields'], path='/tmp')}, {'edit': {'old': 'x', 'new': 'y'}}):
            self.assert_invalid(dict(self.create, **changes))
        update = dict(self.create, expected=self.digest, fields={'status': 'draft'}, edit={'old': 'x', 'new': ''})
        del update['body']
        validate(update)
        self.assert_invalid(dict(update, edit={'old': '', 'new': 'x'}))
        self.assert_invalid(dict(update, body='replacement'))
        self.assert_invalid({'action': 'search', 'query': 'é' * 129})
        self.assert_invalid({'action': 'search', 'query': 'abc', 'generation': -1})
        validate({'action': 'search', 'query': 'é' * 128, 'generation': 2**53 - 1})
