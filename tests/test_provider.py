import unittest
from unittest.mock import patch

from crossreview.contracts import Blocked
from crossreview.provider import Destination, inspect_provider, require_ready, settings


class ProviderTests(unittest.TestCase):
    def test_unknown_account_or_credits_blocks(self):
        good = {'version': '1.5.30', 'signed_in': True, 'account_key': 'synthetic-id',
                'model': 'gemini-4-neon-high', 'useG1Credits': False}
        with patch('crossreview.provider.shutil.which', return_value='/synthetic/agy'):
            ready = inspect_provider(lambda _: good)
            self.assertEqual(require_ready(ready), Destination('antigravity', 'synthetic-id', 'gemini-4-neon-high'))
            for change in ({'signed_in': False}, {'account_key': None},
                           {'account_key': ['one', 'two']}, {'useG1Credits': None},
                           {'model': 'other-model'}, {'useG1Credits': True},
                           {'useG1Credits': 0}):
                with self.subTest(change=change):
                    status = inspect_provider(lambda _: dict(good, **change, token='SECRET'))
                    with self.assertRaises(Blocked) as caught:
                        require_ready(status)
                    self.assertNotIn('SECRET', repr(status) + str(caught.exception))
            unsupported = inspect_provider(lambda _: {})
            with self.assertRaises(Blocked):
                require_ready(unsupported)

    def test_default_does_not_run_provider(self):
        with (patch('crossreview.provider.shutil.which', return_value='/synthetic/agy'),
              patch('subprocess.Popen') as launch):
            status = inspect_provider()
            launch.assert_not_called()
        self.assertIn('account_identity_unsupported', status.reasons)
        self.assertIn('effective_credits_unsupported', status.reasons)
        with self.assertRaises(Blocked):
            require_ready(status)

    def test_restrictive_settings(self):
        policy = settings()
        self.assertIs(policy['useG1Credits'], False)
        self.assertEqual(policy['agentMode'], '')
        self.assertIs(policy['allowNonWorkspaceAccess'], False)
        self.assertEqual(policy['toolPermission'], 'strict')
        self.assertEqual(set(policy['permissions']['deny']), {'command(*)',
                         'unsandboxed(*)', 'write_file(*)', 'mcp(*)', 'read_url(*)',
                         'execute_url(*)', 'download_url(*)'})
