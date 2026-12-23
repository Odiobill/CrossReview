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
                    reply = Reply(json.dumps(response['body']), 'gemini-4-neon-high', 'end_turn')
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
            return assess(job, Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn'))

        for evidence in ('src.py', ['src.py']):
            with self.subTest(deferred_evidence=evidence):
                body['deferred'] = [dict(id='new', severity='major', claim='unrelated', evidence=evidence)]
                result = check()
                self.assertEqual((result.state, result.decision), ('complete', 'approve'))
                self.assertEqual(result.details['deferred'][0], dict(body['deferred'][0], evidence='src.py'))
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
            return assess(job, Reply(text, 'gemini-4-neon-high', 'end_turn'), refs)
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
                reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn')
                self.assertEqual(assess(job, reply).state, 'invalid')
        body = fixtures['fix']['positive']['body']
        body['dispositions'][0]['status'] = 'deferred'
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'unknown', 'bug', 'src.py'),),
                         ('F1',), 'report')
        reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn')
        self.assertEqual(assess(job, reply).state, 'invalid')

        # Prior unresolved findings may leave new_breakage approved while the round is open.
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'major', 'bug', 'src.py'),),
                         ('F1',), 'report')
        body['dispositions'][0]['status'] = 'open'
        body['decision'] = 'open'
        reply = Reply(json.dumps(body), 'gemini-4-neon-high', 'end_turn')
        self.assertEqual(assess(job, reply).decision, 'open')

    def test_shipping_regression_evidence(self):
        job = Assignment('ordinary', 'review', 'user', None, 'working', None, None,
                         ('shipping.py', 'other.py'), (), (), (), 'report')
        finding = dict(id='F1', severity='major', claim='Free shipping excludes 5000 cents.')
        body = dict(kind='ordinary', decision='open', dimensions={
            'conclusion': dict(decision='open', claim='Threshold changed.', reference='shipping.py')
        }, findings=[finding], dispositions=[], deferred=[], questions=[], limitations=[])
        for evidence in ('shipping.py', ['shipping.py']):
            with self.subTest(evidence=evidence):
                finding['evidence'] = evidence
                text = json.dumps(body)
                reply = Reply(text, 'gemini-4-neon-high', 'end_turn')
                result = assess(job, reply)
                self.assertEqual((result.state, result.decision), ('complete', 'open'))
                self.assertEqual(result.evidence[0].evidence, 'shipping.py')
                self.assertEqual(result.details['findings'][0]['evidence'], 'shipping.py')
                self.assertEqual(reply.text, text)
        for evidence in ([], ['shipping.py', 'other.py'], ['shipping.py', 'shipping.py'],
                         [['shipping.py']], [1], [None], [True], [{}], ['unknown.py'],
                         ['shipping.py:1'], [' shipping.py'], 'unknown.py', 'shipping.py:1'):
            with self.subTest(evidence=evidence):
                finding['evidence'] = evidence
                self.assertEqual(assess(job, Reply(json.dumps(body), 'model', 'end_turn')).state, 'invalid')

    def test_array_compatibility_is_limited_to_finding_evidence(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (Finding('F1', 'minor', 'bug', 'src.py'),), ('F1',), 'report')
        body = fixtures['fix']['positive']['body']
        for field in (body['dimensions']['new_breakage'], body['dispositions'][0]):
            with self.subTest(field=field):
                field['reference'] = ['src.py']
                self.assertEqual(assess(job, Reply(json.dumps(body), 'model', 'end_turn')).state, 'invalid')
                field['reference'] = 'src.py'
        delegate = Assignment('delegate', 'draft', 'user', None, 'committed', None, None,
                              ('src.py',), (), (), (), 'report')
        body = fixtures['delegate']['draft']['body']
        for sources in ('src.py', [['src.py']]):
            with self.subTest(sources=sources):
                body['sources'] = sources
                self.assertEqual(assess(delegate, Reply(json.dumps(body), 'model', 'end_turn')).state, 'invalid')

    def test_review_rubric_illustrates_scalar_evidence(self):
        job = Assignment('ordinary', 'review', 'user', None, 'working', None, None,
                         ('src.py',), (), (), (), 'report')
        prompt = rubric(job)
        self.assertIn('single JSON string', prompt)
        example, _ = json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])
        self.assertIsInstance(example['evidence'], str)
