"""One native synthetic personal ACP assignment."""
import json
from pathlib import Path


def send(**fields):
    print(json.dumps(dict(jsonrpc='2.0', **fields)), flush=True)


def receive(method):
    request = json.loads(input())
    assert request['method'] == method
    return request['params']


def run(version, model, replies):
    profile = Path.home() / '.gemini/antigravity-cli'
    receive('initialize')
    send(id=1, result=dict(protocolVersion=1, agentInfo=dict(name='Antigravity ACP Server', version=version)))
    assert receive('session/new') == dict(cwd=str(Path.cwd()), mcpServers=[])
    send(id=2, result=dict(sessionId='one', models=dict(currentModelId=model), modes=dict(currentModeId='default')))
    prompt = receive('session/prompt')
    package = json.loads(prompt['prompt'][0]['text'])
    assert package['files']['file.txt'] == Path('file.txt').read_text()
    assert 'ignored marker' not in str(package)
    kind = package['assignment']['kind']
    with (profile / 'turns').open('a') as marker:
        print(kind, file=marker)
    send(method='session/update', params=dict(sessionId='one', update=dict(
        sessionUpdate='agent_message_chunk', content=dict(type='text', text=json.dumps(replies[kind])))))
    send(id=3, result=dict(stopReason='end_turn'))
