"""One synthetic native ACP process per assignment."""
import json
from pathlib import Path

from acp_peer import receive, result, send


def record(event):
    with (Path.home() / 'events').open('a') as log:
        print(event, file=log)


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
if 'Investigate the label' in prompt:
    label = Path('label.txt').read_text().strip()
    assert label not in prompt
    body = dict(kind='delegate', text=label, sources=['label.txt'], limitations=[])
else:
    replies = Path(__file__).with_name('replies.json').read_text()
    body = json.loads(replies.replace('src.py', 'file.txt'))['ordinary']['negative']['body']
send(method='session/update', params=dict(sessionId='session', update=dict(
    sessionUpdate='agent_message_chunk', content=dict(type='text', text=json.dumps(body)))))
result(request, stopReason='end_turn')
