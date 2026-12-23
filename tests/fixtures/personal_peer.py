"""One anonymous initialize or one synthetic personal ACP assignment."""
import json
import socket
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
    if profile.exists():
        assert receive('session/new') == dict(cwd='/project', mcpServers=[])
        assert Path('/project/file.txt').read_text() == 'updated'
        send(id=2, result=dict(sessionId='one', models=dict(currentModelId=model), modes=dict(currentModeId='default')))
        prompt = receive('session/prompt')
        kind = json.loads(prompt['prompt'][0]['text'])['assignment']['kind']
        with (profile / 'turn').open('x') as marker:
            marker.write(kind)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect('/run/session/bus')
            client.sendall(kind.encode())
        send(method='session/update', params=dict(sessionId='one', update=dict(
            sessionUpdate='agent_message_chunk', content=dict(type='text', text=json.dumps(replies[kind])))))
        send(id=3, result=dict(stopReason='end_turn'))
