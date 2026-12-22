"""Operator-only anonymous ACP handshake, with no permission to send project data."""

import argparse
import json
import os
from pathlib import Path
import re
import sys
import subprocess
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugin'))

from crossreview.acp import _Transport, _require_protocol_version, _result
from crossreview.contracts import Blocked
from crossreview.isolation import _confined, _provider_arguments
from crossreview.screen import Package, _hash, _json


def preflight(binary: Path, timeout_s: float = 10) -> dict:
    report = {'cli_version': None, 'anonymous_handshake': 'failed', 'release_blocked': True,
              'unresolved': ['stable_account_identity', 'effective_credit_policy',
                             'runtime_model', 'isolated_sign_in']}
    try:
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise Blocked('binary_unavailable')
        binary = binary.resolve(strict=True)
        with binary.open('rb') as stream:
            if stream.read(4) != b'\x7fELF':
                raise Blocked('native_binary_required')
        manifest, diff, prompt = {'files': {}, 'excluded': {}}, _hash(b''), b''
        digest = _hash(_json({'prompt': _hash(prompt), 'manifest': manifest, 'diff': diff}))
        package = Package(prompt, {}, digest, diff, manifest)
        with _confined(package, binary, _provider_arguments(), lambda: True) as child:
            transport = _Transport(child, time.monotonic() + min(timeout_s, 10))
            transport.send({'id': 1, 'method': 'initialize', 'params': {'protocolVersion': 1,
                            'clientCapabilities': {}}})
            result = _result(transport.receive(), 1)
            _require_protocol_version(result)
            info = result.get('agentInfo')
            if not isinstance(info, dict) or info.get('name') != 'Antigravity ACP Server':
                raise Blocked('agent_identity_unverified')
            version = info.get('version')
            if not isinstance(version, str) or not re.fullmatch(r'\d{1,5}\.\d{1,5}\.\d{1,5}(?:-\d{1,5})?', version, re.ASCII):
                raise Blocked('version_unverified')
            report['cli_version'] = version
            transport.send({'id': 2, 'method': 'session/new', 'params': {'cwd': str(child.root),
                                                                        'mcpServers': []}})
            response = transport.receive()
            error = response.get('error')
            if (type(response.get('id')) is not int or response['id'] != 2 or 'method' in response
                    or 'result' in response or not isinstance(error, dict)
                    or type(error.get('code')) is not int or error['code'] != -32000
                    or error.get('message') != 'Authentication required'):
                raise Blocked('anonymous_refusal_unverified')
        report['anonymous_handshake'] = 'passed'
    except Blocked as exc:
        report['reason'] = exc.code
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
        report['reason'] = 'preflight_failed'
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    args = parser.parse_args()
    report = preflight(args.binary)
    print(json.dumps(report, sort_keys=True))
    return 0 if report['anonymous_handshake'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
