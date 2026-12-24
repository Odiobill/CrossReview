"""Offline stock-protocol exercise and operator evidence checker."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from itertools import count
import json
import os
from pathlib import Path
import re
import runpy
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from crossreview.contracts import Json

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests/fixtures'
MATRIX = json.loads((FIXTURES / 'scenarios.json').read_text())


def build_digest():
    from tools.build_plugin import build
    with TemporaryDirectory() as temp:
        stage = build(Path(temp) / 'plugin')
        files = [(str(p.relative_to(stage)), sha256(p.read_bytes()).hexdigest())
                 for p in sorted(stage.rglob('*')) if p.is_file()]
        return sha256(json.dumps(files).encode()).hexdigest()


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate key')
    return obj


def check(evidence: Path) -> list[str]:
    digest = build_digest()
    needed = {f'{client}.{mode}.{name}': expected
              for client in ('desktop', 'cli') for mode in ('standalone', 'superpowers')
              for name, expected in MATRIX[mode].items()}
    needed.update({f'cli.simulated.{name}': expected for name, expected in MATRIX['simulated'].items()})
    needed['desktop.live.implement'] = MATRIX['live']['implement']
    # Additional Desktop trials are checked if supplied. No signed-in CLI trial is in scope.
    allowed = {**needed, **{f'desktop.live.{name}': row for name, row in MATRIX['live'].items()}}
    try:
        rows = json.loads(evidence.read_text(), object_pairs_hook=unique)
        if not isinstance(rows, list):
            raise ValueError
        seen, versions, bad = set(), {}, set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            client, version = row['client'], row['version']
            key = '.'.join((client, row['mode'], row['scenario']))
            if key not in allowed or key in seen:
                bad.add(key)
                continue
            seen.add(key)
            expected = dict(client=client, version=version, mode=row['mode'],
                            scenario=row['scenario'], build=digest, source='stock',
                            cleanup=True, **allowed[key])
            comparison = dict(row)
            if row['scenario'] in ('vault_capture', 'vault_recall'):
                count = comparison.pop('vault_calls', None)
                expected.pop('vault_calls')
                if type(count) is not int or count <= 0:
                    bad.add(key)
            if (not re.fullmatch(r'\d+(?:\.\d+)+(?:-[\w.-]+)?', version)
                    or json.dumps(comparison, sort_keys=True) != json.dumps(expected, sort_keys=True)):
                bad.add(key)
            versions.setdefault(client, set()).add(version)
        for client, values in versions.items():
            if len(values) != 1:
                bad.update(k for k in needed if k.startswith(client + '.'))
        return sorted((needed.keys() - seen) | bad)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return sorted(needed)


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def scripted_peer(mode, home):
    from tests.fixtures.acp_peer import receive, send, result
    result(receive(), protocolVersion=1)
    session = receive()
    require(Path.cwd() == home / 'repo' and session['params']['cwd'] == str(Path.cwd()), 'wrong worktree')
    result(session, sessionId='session', models={'currentModelId': 'gemini-4-neon-high'},
           modes={'currentModeId': 'default'})
    request = receive()
    require(request['method'] == 'session/prompt', 'prompt missing')
    with (home / 'prompts').open('ab') as log:
        log.write(b'1')
    if mode in ('cancel', 'timeout', 'crash', 'concurrent', 'stale'):
        # Hold the reply until the test action or EOF on server death.
        while not (home / 'release').exists():
            if select.select([sys.stdin], [], [], .05)[0]:
                return
    kind = mode if mode in ('task', 'fix', 'branch', 'delegate', 'document') else 'ordinary'
    if kind == 'branch':
        require(len(json.dumps(request)) > 200000, 'missing cumulative diff')
        time.sleep(1)
    variant = {'fix': 'negative', 'delegate': 'draft'}.get(kind, 'positive')
    body = json.loads((FIXTURES / 'replies.json').read_text())[kind][variant]['body']
    send(method='session/update', params=dict(sessionId='session', update=dict(
        sessionUpdate='agent_message_chunk', content=dict(type='text', text=json.dumps(body)))))
    result(request, stopReason='end_turn')


def staged_server(mode, home):
    sys.path.insert(0, str(home / 'plugin'))
    from crossreview import acp, service
    from crossreview.contracts import Blocked
    sys.path.insert(1, str(ROOT))
    from tests.fakes import Provider

    class Script(Provider):
        @contextmanager
        def launch(self, root, destination, authorized):
            if not authorized():
                raise Blocked('authorization_withdrawn')
            with subprocess.Popen([sys.executable, '-IB', __file__, '_peer', mode], cwd=root,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as peer:
                try:
                    yield SimpleNamespace(stdin=peer.stdin, stdout=peer.stdout,
                                          root=root, shutdown=peer.kill)
                finally:
                    peer.kill()

        def run_turn(self, *args, **kwargs):
            return acp.run_turn(*args, timeout_s=2 if mode == 'timeout' else 10, **kwargs)

    factory = service.Service
    with patch.object(service, 'Service', lambda store: factory(store, Script())):
        runpy.run_path(str(home / 'plugin/launch.py'), run_name='__main__')


@contextmanager
def client(home, mode, job):
    with subprocess.Popen([sys.executable, '-IB', __file__, '_server', mode],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as server:
        def send(**fields):
            server.stdin.write(json.dumps(dict(jsonrpc='2.0', **fields)).encode() + b'\n')

        def read():
            require(select.select([server.stdout], [], [], 20)[0], 'MCP timeout')
            return json.loads(server.stdout.readline())

        def call(name, args):
            send(id=1, method='tools/call', params=dict(name=name, arguments=args,
                 _meta={'x-codex-turn-metadata': {'workspaces': {str(home / 'repo'): {}}}}))

        def result():
            return read()['result']['structuredContent']

        try:
            send(id=0, method='initialize', params=dict(protocolVersion='2025-11-25',
                 clientInfo=dict(name='test', version='1'), capabilities={'elicitation': {'form': {}}}))
            require('instructions' in read()['result'], 'initialization')
            send(method='notifications/initialized')
            call('delegate' if mode == 'delegate' else 'review', job)
            yield SimpleNamespace(read=read, send=send, call=call, result=result, kill=server.kill)
        finally:
            server.stdin.close()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
                raise


def scenario(home, mode):
    from tests.cases import wire
    from tests.repos import make_repo, run
    from tools.build_plugin import build
    build(home / 'plugin')
    repo = make_repo(home / 'repo')
    job = wire(mode if mode in ('task', 'fix', 'branch', 'delegate', 'document') else 'ordinary')
    job.update(base='HEAD', target_mode='working', context_paths=['src.py'])
    del job['head']
    for path in job.get('artifacts', {}).values():
        (repo / path).parent.mkdir(exist_ok=True)
        (repo / path).write_text('Synthetic review material')
    source = repo / 'src.py'
    source.write_text('value = 1\n')
    run(repo, 'add', '.')
    if mode in ('task', 'fix', 'branch'):
        job.update(target_mode='committed',
                   base=run(repo, 'rev-parse', 'HEAD').decode().strip(), head='HEAD')
        run(repo, 'commit', '-qm', 'first')
    if mode == 'branch':
        job.update(prior_findings=wire('fix')['prior_findings'])
        source.write_text('value = 2\n' * 25000)
        run(repo, 'commit', '-qam', 'second')
    log = home / 'prompts'
    log.touch()
    with client(home, mode, job) as first:
        form = first.read()
        require(form.get('method') == 'elicitation/create', form)
        first.send(id=form['id'], result=dict(action='accept', content=dict(enable=True)))
        deadline = time.monotonic() + 8
        while not log.stat().st_size and time.monotonic() < deadline:
            time.sleep(.02)
        require(log.stat().st_size, 'no submission')
        if mode == 'crash':
            first.kill()
        else:
            if mode == 'cancel':
                first.send(method='notifications/cancelled', params=dict(requestId=1))
            if mode == 'stale':
                source.write_text('value = 3')
            if mode == 'concurrent':
                with client(home, mode, job) as other:
                    require(other.result()['state'] == 'pending', 'duplicate accepted')
            if mode in ('stale', 'concurrent'):
                (home / 'release').touch()
            outcome = first.result()
            if mode in ('cancel', 'stale'):
                reason = 'cancelled' if mode == 'cancel' else 'inputs_changed'
                require(outcome['state'] == 'pending' and reason in outcome['limitations'], outcome)
            elif mode == 'timeout':
                require(outcome['route'] == 'native' and 'acp_timeout' in outcome['limitations'], outcome)
            else:
                verdict = {'delegate': 'delivered', 'fix': 'open'}.get(mode, 'approve')
                require(outcome['state'] == 'complete' and outcome['decision'] == verdict
                        and outcome['route'] == 'external', outcome)
    receipt = None
    if mode in ('crash', 'timeout'):
        with client(home, mode, job) as restarted:
            outcome = restarted.result()
            require(outcome['state'] == ('fallback' if mode == 'crash' else 'pending'), outcome)
            restarted.call('manage', {'action': 'status'})
            receipt = SimpleNamespace(**restarted.result()['recent'][0])
            require(receipt.route == receipt.state == 'native', receipt)
    require(log.stat().st_size == 1, 'duplicate submission')
    return SimpleNamespace(prompt_count=log.stat().st_size), receipt


@contextmanager
def vault_client(home, stage, calls, *, form=None, local_only=False, private=()):
    env = dict(HOME=str(home), PATH=f"{home / '.local/bin'}:{home / 'bin'}:/usr/bin:/bin",
               GIT_CONFIG_NOSYSTEM='1', LANG='C.UTF-8')
    with subprocess.Popen([sys.executable, '-ISB', str(stage / 'launch.py')],
                          cwd=stage, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          bufsize=0) as server:
        def send(**fields):
            server.stdin.write(json.dumps(dict(jsonrpc='2.0', **fields)).encode() + b'\n')

        request_ids = count(1)

        def request(method, **params):
            ident = next(request_ids)
            send(id=ident, method=method, params=params)
            deadline = time.monotonic() + 10
            while True:
                frame = bytearray()
                while not frame.endswith(b'\n'):
                    remaining = deadline - time.monotonic()
                    require(remaining > 0 and select.select([server.stdout], [], [], remaining)[0],
                            'vault MCP timeout')
                    chunk = os.read(server.stdout.fileno(), 65536)
                    require(chunk and len(frame) + len(chunk) <= 1024 * 1024, 'vault MCP frame')
                    frame.extend(chunk)
                reply = json.loads(frame)
                if reply.get('method') != 'elicitation/create':
                    break
                require(form is not None, 'unexpected MCP form')
                send(id=reply['id'], result=form(reply['params']))
            require(type(reply.get('id')) is int and reply['id'] == ident and 'result' in reply, reply)
            return reply['result']

        def call(name, /, **args):
            calls[name] += 1
            return request('tools/call', name=name, arguments=args,
                           _meta={'x-codex-turn-metadata': {'workspaces': {str(home / 'repo'): {}},
                                                           'local_only': local_only}})['structuredContent']

        try:
            hello = request('initialize', protocolVersion='2025-11-25',
                            capabilities={'elicitation': {'form': {}}} if form else {})
            send(method='notifications/initialized')
            tools = request('tools/list')['tools']
            require({tool['name'] for tool in tools} == {'review', 'delegate', 'manage', 'vault'}, 'tool discovery')
            require(not any(term in json.dumps([hello, tools]) for term in private), 'private discovery metadata')
            yield call
        finally:
            server.stdin.close()
            try:
                require(server.wait(timeout=3) == 0, 'vault launcher failed')
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=3)
                raise


def install_peer(home: Path):
    """Provide a synthetic native executable only inside the disposable profile."""
    cli = home / '.local/bin/agy'
    cli.parent.mkdir(parents=True)
    peer = FIXTURES / 'packaged_peer.py'
    source = f'''#include <unistd.h>
int main(int argc, char **argv) {{
    execl({json.dumps(sys.executable)}, {json.dumps(sys.executable)}, "-B", {json.dumps(str(peer))},
          argv[1], argc > 2 ? argv[2] : NULL, (char *)0);
    return 1;
}}
'''
    subprocess.run(['cc', '-x', 'c', '-', '-o', cli], input=source, text=True, check=True)


def plan_scenario(home: Path) -> Json:
    from tests.repos import make_repo
    from tools.build_plugin import build
    stage = build(home / 'plugin')
    with patch.dict(os.environ, {'HOME': str(home), 'PATH': '/usr/bin:/bin',
                                 'GIT_CONFIG_NOSYSTEM': '1'}, clear=True):
        repo = make_repo(home / 'repo')
        install_peer(home)
    forms = []

    def form(params):
        require(params['requestedSchema']['required'] == ['enable'], params)
        forms.append(params)
        return dict(action='accept', content=dict(enable=len(forms) > 1))

    terms = dict(action='authorize_plan', name='PrivateShipping', scope='Shipping notes only',
                 completion='Notes verified', request_id='initial')
    job = dict(kind='implement', origin='user', target_mode='working', task_id='ship-notes',
               purpose='Write shipping notes', deliverable='Notes', criteria=['Explain the threshold'],
               write_paths=['shipping.txt'])
    with vault_client(home, stage, Counter(), form=form) as call:
        for _ in range(2):
            require(call('manage', **terms)['state'] == 'declined', 'decline replay')
        require(call('manage', action='status')['grant'] == 'missing', 'partial enrollment')
        old = call('manage', **dict(terms, request_id='explicit'))['plan_id']
        lost = call('delegate', **job, plan=old)
        require(lost['state'] == 'incomplete' and lost['route'] == 'none', lost)

    private = (old, terms['name'], str(repo), lost['receipt_id'])
    with vault_client(home, stage, Counter(), local_only=True, private=private) as call:
        partial, = call('manage', action='plan_status', plan_id=old)['tasks']
        require(partial['state'] == 'uncertain' and partial['receipt_id'] == lost['receipt_id']
                and partial['write_paths'] == ['shipping.txt'], partial)
        require((repo / 'shipping.txt').read_text() == 'Free above EUR 50\n', 'missing partial changes')
        follow = dict(job, task_id='follow', write_paths=['follow.txt'])
        require(call('delegate', **follow, plan=old).get('reason') == 'local_only', 'local-only')
        require(call('manage', action='revoke_plan', plan_id=old)['state'] == 'revoked', 'revocation')

    with vault_client(home, stage, Counter(), form=form, private=private) as call:
        new = call('manage', **dict(terms, request_id='replacement'))['plan_id']
        require(new != old, 'plan ID reused')
        require('plan_inactive' in call('delegate', **follow, plan=old)['limitations'], 'revoked dispatch')
        require('existing_edits' in call('delegate', **job, plan=new)['limitations'], 'dirty overlap')
        require(call('delegate', **job, plan=old)['receipt_id'] == lost['receipt_id'], 'receipt replay')
        plans = call('manage', action='plan_status')['plans']
        require([(p['plan_id'], p['state']) for p in plans] == [(new, 'active'), (old, 'revoked')], plans)
    events = (home / 'events').read_text().splitlines()
    require(len(forms) == 3 and events == ['launch', 'submission'], 'unexpected form or external action')
    return dict(dispositions=[p['state'] for p in reversed(plans)], partial=partial,
                submissions=events.count('submission'), forms=len(forms))


def vault_scenario(home: Path) -> Json:
    from tests.repos import make_repo, run
    from tools.build_plugin import build
    stage = build(home / 'plugin')
    with patch.dict(os.environ, {'HOME': str(home), 'PATH': '/usr/bin:/bin',
                                 'GIT_CONFIG_NOSYSTEM': '1'}, clear=True):
        repo = make_repo(home / 'repo')
        root = home / 'vault'
        root.mkdir()
        run(root, 'init', '-q')
    folder = root / 'shared'
    folder.mkdir()
    binary = home / 'bin'
    binary.mkdir()
    sentinel = home / 'provider-started'
    agy = binary / 'agy'
    agy.write_text('#!/bin/sh\ntouch "$HOME/provider-started"\n')
    agy.chmod(0o755)
    procedure = 'Release then smoke'
    require(procedure not in (repo / 'file.txt').read_text(), 'procedure in source')
    calls = Counter()
    with vault_client(home, stage, calls) as first:
        status = first('vault', action='status')
        connected = first('vault', action='connect', generation=status['generation'], path=str(root))
        adopted = first('vault', action='adopt', generation=connected['generation'], collection='shared',
                        identity=connected['unadopted']['shared'], listing=True)
        target = dict(generation=adopted['generation'], collection='shared', name='staging.md')
        created = first('vault', **target, action='save', expected='absent', body=procedure,
                        fields=dict(type='procedure', title='Staging procedure', description='Synthetic steps'),
                        evidence='Confirmed staging instructions')
        require(created['outcome'] == 'created', created)
        with vault_client(home, stage, calls) as second:
            found = second('vault', action='search', query='Staging procedure')
            require(len(found['matches']) == 1 and found['matches'][0]['digest'] == created['digest'], found)
            record = second('vault', **target, action='read')
            require(procedure in record['body'], record)
            repeated = second('vault', **target, action='save', expected=record['digest'], fields={})
            require(repeated['outcome'] == 'unchanged', repeated)
            corrected = second('vault', **target, action='save', expected=record['digest'], fields={},
                               edit=dict(old=procedure, new='Smoke then release'))
            require(corrected['outcome'] == 'updated', corrected)
            stale = first('vault', **target, action='save', expected=record['digest'], fields={})
            require(stale.get('reason') == 'conflict', stale)
            retired = second('vault', **target, action='retire', expected=corrected['digest'])
            require(retired['outcome'] == 'retired', retired)
            require(second('vault', action='search', query='Staging procedure')['matches'] == [], 'retired recall')
            revived = second('vault', **target, action='save', expected=retired['digest'], fields={},
                             edit=dict(old='Smoke then release', new=procedure), evidence='New staging observation')
            require(revived['outcome'] == 'relearned', revived)
            disconnected = second('vault', action='disconnect', generation=target['generation'])
            require(disconnected['generation'] != target['generation'], disconnected)
            stale = first('vault', **target, action='save', expected=revived['digest'], fields={})
            require(stale.get('reason') in ('stale_generation', 'disconnected'), stale)
    require(procedure in (folder / 'staging.md').read_text(), 'plain note missing')
    require('[Staging procedure](./staging.md)' in (folder / 'index.md').read_text(), 'plain link missing')
    require(not sentinel.exists(), 'provider launched')
    return dict(procedure=procedure, provider_calls=int(sentinel.exists()),
                assignment_calls=calls['review'] + calls['delegate'], vault_calls=calls['vault'])


def exercise(mode):
    with TemporaryDirectory() as temp, patch.dict(os.environ, {
            'HOME': temp, 'PATH': '/usr/bin:/bin', 'GIT_CONFIG_NOSYSTEM': '1'}, clear=True):
        return scenario(Path(temp), mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'offline', 'digest'])
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    if args.action == 'digest':
        print(build_digest())
    elif args.action == 'check':
        if not args.evidence:
            parser.error('--evidence required')
        missing = check(args.evidence)
        print('SKIP cli.live (signed-in CLI trial excluded from personal validation)')
        print('BLOCKED' if missing else 'PASS', *missing)
        return bool(missing)
    else:
        return subprocess.call(['bwrap', '--unshare-net', '--ro-bind', '/', '/', '--dev', '/dev',
                                '--proc', '/proc', '--tmpfs', '/var/tmp', '--setenv', 'TMPDIR', '/var/tmp',
                                sys.executable, '-IB',
                                __file__, '_offline'])


if __name__ == '__main__':
    if sys.argv[1:2] == ['_server']:
        staged_server(sys.argv[2], Path.home())
    else:
        sys.path[:0] = [str(ROOT), str(ROOT / 'plugin')]
        if sys.argv[1:2] == ['_peer']:
            scripted_peer(sys.argv[2], Path.home())
        elif sys.argv[1:] == ['_offline']:
            for name in ('task', 'fix', 'branch', 'document', 'ordinary', 'delegate', 'cancel',
                         'stale', 'crash', 'concurrent', 'timeout'):
                exercise(name)
                print('PASS', name, flush=True)
            with TemporaryDirectory() as temp:
                vault_scenario(Path(temp))
            print('PASS vault', flush=True)
            # Exercise the shipped launcher with a synthetic native executable.
            from tests.test_packaged_native import PackagedNativeTests
            PackagedNativeTests('test_packaged_writable_shipping').debug()
            print('PASS packaged implement and interruption (simulated)', flush=True)
            PackagedNativeTests('test_twelve_tasks_across_sessions').debug()
            print('PASS packaged twelve-task plan across sessions (simulated)', flush=True)
            with TemporaryDirectory() as temp:
                plan_scenario(Path(temp))
            print('PASS packaged plan refusal, recovery and replacement (simulated)', flush=True)
        else:
            sys.exit(main())
