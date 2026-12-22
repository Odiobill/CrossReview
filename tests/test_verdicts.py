import json
from pathlib import Path
import unittest

from crossreview.acp import Reply
from crossreview.contracts import Assignment, Finding
from crossreview.verdicts import assess, rubric


class VerdictTests(unittest.TestCase):
    def test_unresolved_is_a_verdict(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        for kind, cases in fixtures.items():
            job = Assignment(kind, 'review', 'user', None, 'committed', None, None,
                             ('src.py',), (), (Finding('F1', 'major', 'bug', 'src.py'),),
                             ('F1',), 'questions only' if kind == 'document' else 'report')
            for name, response in cases.items():
                with self.subTest(kind=kind, case=name):
                    reply = Reply(json.dumps(response['body']), 'gemini-4-neon-high', 'end_turn', ())
                    result = assess(job, reply)
                    self.assertEqual(result.state, response['state'])
                    self.assertEqual(result.decision, response.get('decision'))
            self.assertIn('JSON', rubric(job))

    def test_scoped_fix_separates_deferred_observations(self):
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'minor', 'bug', 'src.py'),),
                         ('F1',), 'report')
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        body = fixtures['fix']['positive']['body']

        def check():
            return assess(job, Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn', ()))

        with self.subTest('out-of-scope major'):
            body['deferred'] = [dict(id='new', severity='major', claim='unrelated', evidence='src.py')]
            result = check()
            self.assertEqual((result.state, result.decision), ('complete', 'approve'))
            self.assertEqual(result.details['deferred'], body['deferred'])
        with self.subTest('selected minor must have a disposition'):
            body['deferred'] = []
            body['dispositions'][0]['status'] = 'deferred'
            self.assertEqual(check().state, 'invalid')

    def test_exact_references_and_duplicate_json(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        body = fixtures['ordinary']['positive']['body']
        job = Assignment('ordinary', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (), (), 'report')
        def check(text, refs=None):
            return assess(job, Reply(text, 'gemini-4-neon-high', 'end_turn', ()), refs)
        self.assertEqual(check(json.dumps(body), ['other.py']).state, 'invalid')
        self.assertEqual(check(json.dumps(body)).state, 'complete')
        self.assertEqual(check('{"kind":"ordinary",' + json.dumps(body)[1:]).state, 'invalid')
        self.assertEqual(check('APPROVED: quality looks good').state, 'invalid')
        body['findings'] = [dict(id='new', severity='major', claim='bug', evidence='src.py')]
        self.assertEqual(check(json.dumps(body)).state, 'invalid')

    def test_blocking_findings_require_open_dimensions(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        for kind in ('ordinary', 'task'):
            with self.subTest(kind=kind):
                body = fixtures[kind]['positive']['body']
                job = Assignment(kind, 'review', 'user', None, 'committed', None, None,
                                 ('src.py',), (), (), (), 'report')
                body['decision'] = 'open'
                body['findings'] = [dict(id='new', severity='major', claim='bug', evidence='src.py')]
                reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn', ())
                self.assertEqual(assess(job, reply).state, 'invalid')
        body = fixtures['fix']['positive']['body']
        body['dispositions'][0]['status'] = 'deferred'
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'unknown', 'bug', 'src.py'),),
                         ('F1',), 'report')
        reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn', ())
        self.assertEqual(assess(job, reply).state, 'invalid')

        # Prior unresolved findings may leave new_breakage approved while the round is open.
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'major', 'bug', 'src.py'),),
                         ('F1',), 'report')
        body['dispositions'][0]['status'] = 'open'
        body['decision'] = 'open'
        reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn', ())
        self.assertEqual(assess(job, reply).decision, 'open')
