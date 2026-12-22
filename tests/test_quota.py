import json
import os
from shutil import which
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch
import unittest
from datetime import datetime, timezone

from crossreview import quota


def usage(*groups):
    return json.dumps(dict(status='SUCCESS', command=dict(name='usage', data=dict(groups=groups))))


def group(name, *buckets):
    return dict(name=name, buckets=buckets)


def bucket(id, window, fraction, reset=None):
    return dict(id=id, window=window, remaining_fraction=fraction, reset_time=reset)


class QuotaTests(unittest.TestCase):
    def test_separate_allowances_and_resets(self):
        result = quota.parse_usage(usage(
            group('Gemini Models', bucket('gemini-synthetic', '5h', 0, '1970-01-01T01:00:00+01:00'),
                  bucket('gemini-synthetic', 'weekly', 1, '2026-01-02T03:00:00+03:00')),
            group('Claude and GPT Models', bucket('3p-synthetic', '5h', .25), bucket('3p-synthetic', 'weekly', .75))))
        self.assertEqual(result.gemini.five_hour.remaining_fraction, 0)
        self.assertIsNone(result.gemini.five_hour.reset_time)
        self.assertEqual(result.gemini.weekly.reset_time, datetime(2026, 1, 2, tzinfo=timezone.utc))
        self.assertEqual(result.gemini.weekly.remaining_fraction, 1)
        self.assertEqual(result.claude_gpt.five_hour.remaining_fraction, .25)
        self.assertEqual(result.claude_gpt.weekly.remaining_fraction, .75)

    def test_partial_conflicting_and_duplicate_windows(self):
        result = quota.parse_usage(usage(None, group('Gemini Models',
            bucket('3p-synthetic', 'weekly', 1), bucket('other-synthetic', 'weekly', 1), bucket('gemini-synthetic', '5h', .1),
            bucket('gemini-synthetic', '5h', .2), bucket('gemini-synthetic', 'weekly', .9, '2026-01-02T12:00:00'))))
        self.assertIsNone(result.claude_gpt.weekly)
        self.assertIsNone(result.gemini.five_hour)
        self.assertIsNone(result.gemini.weekly.reset_time)
        self.assertEqual(result.gemini.weekly.remaining_fraction, .9)

    def test_invalid_fractions_are_unknown(self):
        for fraction in (True, False, '0', -1, 2, None):
            with self.subTest(fraction=fraction):
                result = quota.parse_usage(usage(group('Gemini Models', bucket(
                    'gemini-synthetic', 'weekly', fraction, '2026-01-02T00:00:00Z'))))
                self.assertIsNone(result.gemini.weekly.remaining_fraction)
                self.assertIsNotNone(result.gemini.weekly.reset_time)

    def test_decimal_fraction_boundaries(self):
        raw = """{"status":"SUCCESS","command":{"name":"usage","data":{"groups":[{"buckets":[
            {"id":"gemini-test","window":"weekly","remaining_fraction":NUMBER,
             "reset_time":"2026-01-02T00:00:00Z"},
            {"id":"gemini-test","window":"5h","remaining_fraction":0.5}
        ]}]}}}"""
        for number in ('-1e-400', '1e-400', '1.00000000000000001', '1e99999999999999999999'):
            with self.subTest(number=number):
                result = quota.parse_usage(raw.replace('NUMBER', number))
                self.assertIsNone(result.gemini.weekly.remaining_fraction)
                self.assertIsNotNone(result.gemini.weekly.reset_time)
                self.assertEqual(result.gemini.five_hour.remaining_fraction, 0.5)

    def test_invalid_envelopes(self):
        good = usage(group('Gemini Models', bucket('gemini-synthetic', 'weekly', .5)))
        for raw in ('{', '[]', '{}', None, ' ' * 2000000 + good, '[' * 1200 + ']' * 1200,
                    good.replace('SUCCESS', 'FAILURE'), good.replace('usage', 'other'),
                    good.replace('"groups":', '"groups": [], "groups":'),
                    good.replace('0.5', 'Infinity'), good.replace('0.5', 'NaN')):
            self.assertIsNone(quota.parse_usage(raw))

    def test_normalized_group_labels_reject_conflicting_family(self):
        for label, id in [(' Claude and GPT Models ', 'gemini-example'),
                          ('Claude and GPT models', 'gemini-example'),
                          ('claude and gpt', 'gemini-example'),
                          ('Claude  and\tGPT Models', 'gemini-example'),
                          ('Gemini  Models', '3p-example'), (' GEMINI ', '3p-example'), ('geMini moDels', '3p-example')]:
            with self.subTest(label=label):
                self.assertIsNone(quota.parse_usage(usage(group(label, bucket(id, '5h', .8)))))

    def test_unnamed_group_uses_explicit_window(self):
        result = quota.parse_usage(usage(dict(buckets=[bucket('gemini-weekly', '5h', .6)])))
        self.assertEqual(result.gemini.five_hour.remaining_fraction, .6)
        self.assertIsNone(result.gemini.weekly)


class ReadQuotaTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.home / '.local/bin/agy'
        self.exe.parent.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.home), 'DBUS_SESSION_BUS_ADDRESS': 'synthetic-bus',
            'XDG_RUNTIME_DIR': '/synthetic-runtime', 'LANG': 'C', 'GIT_DIR': 'private'
        }))
        self.discovered = self.enterContext(patch('shutil.which', return_value=str(self.exe)))
        self.cancel = threading.Event()

    def script(self, body):
        self.exe.write_text('#!/usr/bin/python3\n' + body)
        self.exe.chmod(0o700)

    def read(self):
        return quota.read_quota(self.cancel)

    def test_first_discovered_cli_controls_quota(self):
        raw = usage(group('Gemini Models', bucket('gemini-test', '5h', .5)))
        self.script(f'print({raw!r})')
        other = self.home / 'other-bin'
        other.mkdir()
        decoy = other / 'agy'
        decoy.write_text('#!/bin/sh\nexit 9\n')
        decoy.chmod(0o700)

        # Only synthetic locations can be searched, even if the implementation
        # supplies its own list of system directories.
        def synthetic_which(name, path=None):
            directories = (path if path is not None else os.environ['PATH']).split(os.pathsep)
            safe = [d for d in directories if d in (str(other), str(self.exe.parent))]
            return which(name, path=os.pathsep.join(safe)) if safe else None

        self.discovered.side_effect = synthetic_which
        with patch.dict(os.environ, PATH=os.pathsep.join(map(str, (other, self.exe.parent)))):
            self.assertEqual(self.read(), dict(state='unavailable', reason='quota_cli_unavailable'))
        with patch.dict(os.environ, PATH=os.pathsep.join(map(str, (self.exe.parent, other)))):
            self.assertEqual(self.read()['state'], 'available')

    def test_normal_completion_does_not_signal_reaped_process_group(self):
        raw = usage(group('Gemini Models', bucket('gemini-test', '5h', .5)))
        self.script(f'print({raw!r})')
        with patch('crossreview.quota.os.killpg') as kill:
            self.assertEqual(self.read()['state'], 'available')
            kill.assert_not_called()

    def test_isolated_invocation_and_safe_independent_windows(self):
        raw = usage(group('Gemini Models', bucket('gemini-private', '5h', 0),
                          bucket('gemini-private', 'weekly', None, '2026-01-02T03:00:00+03:00')),
                    group('Claude and GPT Models', bucket('3p-private', 'weekly', .0000000001)))
        # Use the shell to observe the actual environment without Python locale coercion.
        self.exe.write_text(
            '#!/bin/sh\n'
            'test "$#" = 2 && test "$1" = usage && test "$2" = --json || exit 1\n'
            'test "$(stat -c %a .)" = 500 && test -z "$(ls -A)" || exit 1\n'
            'test "$(readlink /proc/self/fd/0)" = /dev/null || exit 1\n'
            'test "$(readlink /proc/self/fd/2)" = /dev/null || exit 1\n'
            'test "$PATH" = /usr/bin:/bin && test "$AGY_CLI_DISABLE_AUTO_UPDATE" = 1 || exit 1\n'
            'test "$XDG_RUNTIME_DIR" = /synthetic-runtime && test "$DBUS_SESSION_BUS_ADDRESS" = synthetic-bus || exit 1\n'
            'test "$LANG" = C && test -z "$GIT_DIR" || exit 1\n'
            'pwd > "$HOME/observed-cwd"\n'
            "echo '" + raw + "'\n")
        self.exe.chmod(0o700)
        result = self.read()
        self.assertEqual(result['state'], 'available')
        checked = datetime.fromisoformat(result.pop('checked_at'))
        self.assertEqual(checked.utcoffset(), timezone.utc.utcoffset(None))
        self.assertEqual(result, dict(state='available',
            gemini=dict(five_hour=dict(remaining_percent=0, reset_time=None),
                        weekly=dict(remaining_percent=None, reset_time='2026-01-02T00:00:00+00:00')),
            claude_gpt=dict(five_hour=None, weekly=dict(remaining_percent=1e-8, reset_time=None))))
        cwd = Path((self.home / 'observed-cwd').read_text().strip())
        self.assertFalse(cwd.exists())
        self.assertFalse(any((parent / '.git').exists() for parent in cwd.parents))

    def test_failed_or_malformed_and_oversized_output(self):
        for body, reason in [
            ("print('private failure'); raise SystemExit(2)", 'quota_command_failed'),
            ("print('private malformed')", 'quota_invalid_output'),
            ("import os; os.write(1, b'\\xff')", 'quota_invalid_output'),
            ("import os, time; os.write(1, b'x' * (1024 * 1024 + 1)); time.sleep(5)", 'quota_output_too_large'),
        ]:
            with self.subTest(reason=reason):
                self.script(body)
                self.assertEqual(self.read(), dict(state='unavailable', reason=reason))

    def test_missing_and_untrusted_locations(self):
        self.script('raise SystemExit(3)')
        for location in (None, 'agy', str(Path.cwd() / 'agy')):
            with self.subTest(location=location):
                self.discovered.return_value = location
                self.assertEqual(self.read(), dict(state='unavailable', reason='quota_cli_unavailable'))
        self.discovered.return_value = str(self.exe)
        (self.home / '.git').touch()
        self.assertEqual(self.read(), dict(state='unavailable', reason='quota_cli_unavailable'))

    def test_cancellation_and_timeout_clean_up_descendant(self):
        marker = self.home / 'survived'
        self.script(
            "import os, time\n"
            "if os.fork() == 0:\n"
            "    time.sleep(1)\n"
            f"    open({str(marker)!r}, 'w').close()\n"
            "    os._exit(0)\n"
            "os._exit(0)\n")
        for reason in ('quota_timeout', 'quota_cancelled'):
            with self.subTest(reason=reason):
                with patch.object(quota, '_TIMEOUT', .3 if reason == 'quota_timeout' else 5, create=True):
                    timer = threading.Timer(.3, self.cancel.set)
                    if reason == 'quota_cancelled':
                        timer.start()
                    try:
                        self.assertEqual(self.read(), dict(state='unavailable', reason=reason))
                    finally:
                        timer.cancel()
                time.sleep(1)
                self.assertFalse(marker.exists())
