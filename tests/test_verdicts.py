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

    def test_fix_template_requires_real_decisions_and_references_for_selected_ids(self):
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('billing.py',), (), (Finding('old', 'major', 'bug', 'billing.py'),
                                               Finding('B"2', 'minor', 'bug', 'billing.py'),
                                               Finding('A', 'major', 'bug', 'billing.py')),
                         ('A', 'B"2'), 'report')
        prompt = rubric(job)
        self.assertIn('{', prompt)
        body, _ = json.JSONDecoder().raw_decode(prompt[prompt.index('{'):])
        self.assertEqual(body, {
            'kind': 'fix', 'decision': '',
            'dimensions': {'new_breakage': {'decision': '', 'claim': '', 'reference': ''}},
            'dispositions': [
                {'id': 'A', 'status': '', 'claim': '', 'reference': ''},
                {'id': 'B"2', 'status': '', 'claim': '', 'reference': ''},
            ],
            'findings': [], 'deferred': [], 'questions': [], 'limitations': [],
        })

        def check():
            return assess(job, Reply(json.dumps(body), 'model', 'end_turn'))

        self.assertEqual(check().state, 'invalid')
        body['decision'] = 'open'
        dimension = body['dimensions']['new_breakage']
        dimension.update(decision='approve', claim='No regression', reference='billing.py')
        first, second = body['dispositions']
        first.update(status='resolved', claim='Boundary fixed', reference='billing.py')
        second.update(status='open', claim='Rounding still fails', reference='billing.py')
        self.assertEqual(check().decision, 'open')
        for item, keys in ((body, ('decision',)), (dimension, ('decision', 'claim', 'reference')),
                           (first, ('status', 'claim', 'reference'))):
            for key in keys:
                with self.subTest(field=key, item=item):
                    previous, item[key] = item[key], ''
                    self.assertEqual(check().state, 'invalid')
                    item[key] = previous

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

    def test_invalid_reply_reasons_do_not_echo_content(self):
        job = Assignment('fix', 'review', 'user', None, 'committed', None, None,
                         ('billing.py',), (), (Finding('A', 'major', 'bug', 'billing.py'),),
                         ('A',), 'report')
        cases = (
            ('| A | private |\n|---|---|', 'invalid_json'),
            ('```json\n{"kind":"fix","claim":"private"}\n```', 'invalid_json'),
            ('{"kind":"fix","claim":"private"', 'invalid_json'),
            ('{"kind":"fix","kind":"private"}', 'invalid_json'),
            ('{"kind":"fix","claim":NaN}', 'invalid_json'),
            ('{"kind":"private"}', 'contract_mismatch'),
            ('{"kind":"fix","limitations":["private"]}', 'contract_mismatch'),
            ('"private"', 'contract_mismatch'),
        )
        for text, reason in cases:
            with self.subTest(text=text):
                result = assess(job, Reply(text, 'model', 'end_turn'))
                self.assertEqual((result.state, result.decision, result.limitations),
                                 ('invalid', None, (reason,)))
                self.assertNotIn('private', repr(result))

    def test_reply_limits_precede_json_decoding(self):
        job = Assignment('ordinary', 'review', 'user', None, 'committed', None, None,
                         ('billing.py',), (), (), (), 'report')
        for reply, reason in ((Reply('{', 'model', 'cancelled'), 'incomplete_response'),
                              (Reply('x' * 1048577, 'model', 'end_turn'), 'response_too_large')):
            with self.subTest(reason=reason):
                result = assess(job, reply)
                self.assertEqual((result.state, result.decision, result.limitations),
                                 ('invalid', None, (reason,)))

    def test_provider_claim_must_be_valid_unicode(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures/replies.json').read_text())
        body = fixtures['ordinary']['positive']['body']
        job = Assignment('ordinary', 'review', 'user', None, 'committed', None, None,
                         ('src.py',), (), (), (), 'report')
        for claim, state in (('Checked \U0001f600', 'complete'), ('\ud800', 'invalid')):
            body['dimensions']['conclusion']['claim'] = claim
            result = assess(job, Reply(json.dumps(body), 'model', 'end_turn'))
            self.assertEqual(result.state, state)
            if state == 'invalid':
                self.assertEqual(result.limitations, ('contract_mismatch',))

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
