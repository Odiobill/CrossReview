"""One synthetic native ACP process per assignment."""
import json
import re
import subprocess
import sys
from pathlib import Path

from acp_peer import receive, result, send


def record(event):
    with (Path.home() / 'events').open('a') as log:
        print(event, file=log)


if sys.argv[1:] == ['usage', '--json']:
    record('quota')
    bucket = dict(id='gemini-weekly', window='weekly', remaining_fraction=0.75)
    data = dict(groups=[dict(name='Gemini', buckets=[bucket])])
    print(json.dumps(dict(status='SUCCESS', command=dict(name='usage', data=data))))
    raise SystemExit

record('launch')
request = receive()
assert request['method'] == 'initialize'
result(request, protocolVersion=1, agentInfo=dict(name='Antigravity ACP Server', version='1.6.1'))
request = receive()
assert request['method'] == 'session/new' and Path(request['params']['cwd']) == Path.cwd()
result(request, sessionId='session', models=dict(currentModelId='gemini-4-neon-high'),
       modes=dict(currentModeId='default'))
request = receive()
assert request['method'] == 'session/prompt'
record('submission')
prompt = json.dumps(request['params']['prompt'])
if match := re.search(r'Write numbered example (\d+)', prompt):
    assert not re.search(r'PrivateSeries|PrivateScope|PrivateEnd|private-request|private-task-|pl_[a-f0-9]{32}', prompt)
    number = int(match[1])
    path = Path(f'example-{9 if number == 10 else number}.txt')
    if number == 10:
        assert path.read_text() == 'Example 9\n'
    path.write_text(f'Example {number}\n')
    body = dict(kind='implement', status='changed', summary='Wrote example.',
                changed_paths=[str(path)], checks=[], limitations=['No automated checks.'])
elif 'Implement free shipping above EUR 50' in prompt:
    assert 'unrelated work' not in prompt
    Path('shipping.py').write_text('def free(total): return total > 50\n')
    Path('test_shipping.py').write_text(
        'from shipping import free\nassert not free(49) and not free(50) and free(51)\n')
    send(id=42, method='session/request_permission', params=dict(
        sessionId='session', options=[dict(kind='allow_once', optionId='once')],
        toolCall=dict(toolCallId='run', title='Run python3 -B test_shipping.py')))
    answer = receive()
    assert answer['id'] == 42 and answer['result']['outcome'] == dict(outcome='selected', optionId='once')
    record('allow_once')
    subprocess.run([sys.executable, '-B', 'test_shipping.py'], check=True)
    body = dict(kind='implement', status='changed', summary='Implemented free shipping above EUR 50.',
                changed_paths=['shipping.py', 'test_shipping.py'],
                checks=[dict(command='python3 -B test_shipping.py', outcome='passed')], limitations=[])
elif 'Write shipping notes' in prompt:
    Path('shipping.txt').write_text('Free above EUR 50\n')
    raise SystemExit
elif 'Investigate the label' in prompt:
    label = Path('label.txt').read_text().strip()
    assert label not in prompt
    body = dict(kind='delegate', text=label, sources=['label.txt'], limitations=[])
else:
    replies = Path(__file__).with_name('replies.json').read_text()
    body = json.loads(replies.replace('src.py', 'file.txt'))['ordinary']['negative']['body']
send(method='session/update', params=dict(sessionId='session', update=dict(
    sessionUpdate='agent_message_chunk', content=dict(type='text', text=json.dumps(body)))))
result(request, stopReason='end_turn')
