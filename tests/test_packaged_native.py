from collections import Counter
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from tests.repos import make_repo, run
from tools.acceptance import vault_client
from tools.build_plugin import build


class PackagedNativeTests(unittest.TestCase):
    def test_native_assignments_through_stdio(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stage = build(home / 'plugin')
        repo = make_repo(home / 'repo')
        label = secrets.token_hex(16)
        (repo / 'label.txt').write_text(label)
        run(repo, 'add', 'label.txt')
        run(repo, 'commit', '-qm', 'reference')
        (repo / 'file.txt').write_text('updated\n')
        cli = home / '.local/bin/agy'
        cli.parent.mkdir(parents=True)
        peer = Path(__file__).resolve().parent / 'fixtures/packaged_peer.py'
        source = f'''#include <unistd.h>
int main(void) {{
    execl({json.dumps(sys.executable)}, {json.dumps(sys.executable)}, "-B", {json.dumps(str(peer))}, (char *)0);
    return 1;
}}
'''
        subprocess.run(['cc', '-x', 'c', '-', '-o', cli], input=source, text=True, check=True)
        log = home / 'events'
        answers = iter([False, True])

        def form(params):
            self.assertFalse(log.exists())
            self.assertIs(params['requestedSchema']['properties']['enable']['default'], False)
            return dict(action='accept', content=dict(enable=next(answers)))

        job = dict(kind='ordinary', purpose='Review changes', origin='user',
                   target_mode='working', base='HEAD', deliverable='review')
        with vault_client(home, stage, Counter(), form=form) as call:
            status = call('manage', action='status')
            self.assertEqual(status['readiness']['state'], 'ready', status['readiness'])
            self.assertEqual(status['grant'], 'missing')
            self.assertFalse(log.exists())
            declined = call('review', **dict(job, purpose='Check before enrollment', context_paths=['file.txt']))
            self.assertEqual((declined['state'], declined['route']), ('fallback', 'native'))
            self.assertFalse(log.exists())
            self.assertEqual(call('manage', action='enable')['grant'], 'enabled')
            result = call('review', **job)
            self.assertEqual((result['state'], result['route'], result['decision']),
                             ('complete', 'external', 'open'), result)
            self.assertEqual(result['evidence'][0]['evidence'], 'file.txt')
            self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'])
            delegate = dict(job, kind='delegate', purpose='Investigate the label', deliverable='diagnosis')
            result = call('delegate', **delegate)
            self.assertEqual((result['state'], result['route'], result['decision']),
                             ('complete', 'external', 'delivered'), result)
            self.assertEqual((result['text'], result['sources']), (label, ['label.txt']))
            self.assertEqual(call('manage', action='disable')['grant'], 'disabled')
            revoked = call('review', **dict(job, external_only=True, context_paths=['label.txt']))
            self.assertEqual((revoked['state'], revoked['route']), ('unavailable', 'none'), revoked)
            self.assertIn('disabled', revoked['limitations'])
            self.assertEqual(log.read_text().splitlines(), ['launch', 'submission'] * 2)
