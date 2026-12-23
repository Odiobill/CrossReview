import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from crossreview.acp import _Transport, run_turn
from crossreview.contracts import Blocked
from crossreview.provider import Destination
from crossreview.screen import Package


def notification(update, session="session"):
    return dict(jsonrpc="2.0", method="session/update", params=dict(sessionId=session, update=update))


class ACPTest(unittest.TestCase):
    def execute(self, mode, authorized=lambda: True, submitted=lambda: True,
                prompt=b"review", timeout=3, heartbeat=None, account="account"):
        peer = subprocess.Popen([sys.executable, "-B", "tests/fixtures/acp_peer.py", mode],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        try:
            process = SimpleNamespace(stdin=peer.stdin, stdout=peer.stdout, root=Path("/project"))
            package = Package(prompt, {"a": b"data", "b": b"other"}, "", "", {})
            return run_turn(process, Destination("antigravity", account, "gemini-4-neon-high"),
                            package, authorized, submitted, timeout, heartbeat=heartbeat)
        finally:
            peer.kill()
            peer.wait(timeout=2)
            peer.stdin.close()
            peer.stdout.close()

    def test_personal_session_contract(self):
        for mode in ("normal", "paid_off", "pre:split", "untrusted_content"):
            with self.subTest(mode=mode):
                self.assertEqual(self.execute(mode, account=None).observed_reads, ("a", "b"))
        before = ("no_server", "bad_server", "other_server", "no_version", "old", "digits",
                  "suffix", "session_server", "session_version", "init_paid", "session_paid",
                  "session_settings", "meta_server", "session_effort", "option_paid", "init_option",
                  "model", "mode_unsafe", "pre:effort_wrong", "nested_paid", "nested_model")
        after = ("nested_update", "params_paid", "envelope_paid",
                 "mode_change", "update:effort_wrong", "update_paid", "update_server",
                 "update_model", "malformed_model", "update_nested", "update_config", "update_option_paid")
        for mode in before + after:
            submitted = []
            with self.subTest(mode=mode):
                with self.assertRaises(Blocked):
                    self.execute(mode, account=None, submitted=lambda: not submitted.append(True))
                self.assertEqual(submitted, [] if mode in before else [True])

    def test_personal_updates_coalesced_with_session_precede_submission(self):
        for case in ("paid", "model", "ambiguous"):
            submitted = []
            with self.subTest(case=case):
                with self.assertRaises(Blocked):
                    self.execute("queued:" + case, account=None, submitted=lambda: not submitted.append(True))
                self.assertEqual(submitted, [])
        self.assertEqual(self.execute("queued:commands", account=None).text, "first second")

    def test_usage_announcements_before_prompt_and_in_turn(self):
        usage = dict(sessionUpdate="usage_update", size=18446744073709551615, used=0)
        commands = dict(sessionUpdate="available_commands_update", availableCommands=[])
        frames = [notification(usage), notification(commands), notification(dict(usage, cost=None)),
                  notification(dict(usage, cost=dict(amount=0.25, currency="USD", _meta={}),
                                    _meta={"vendor/test": 1}))]
        wire = "".join(json.dumps(frame) + "\n" for frame in frames)
        for phase in ("usage_pre", "usage_fragment", "usage_turn"):
            submitted = []
            with self.subTest(phase=phase):
                reply = self.execute(phase + ":" + wire, account=None,
                                     submitted=lambda: not submitted.append(True))
                self.assertEqual(submitted, [True])
                self.assertEqual(reply.text, "first second")

    def test_invalid_usage_is_blocked_at_receipt(self):
        valid = dict(sessionUpdate="usage_update", size=100, used=2)
        malformed = []
        for field in ("size", "used"):
            malformed.append({k: v for k, v in valid.items() if k != field})
            for value in (True, -1, 18446744073709551616, 1.0, "4"):
                malformed.append(dict(valid, **{field: value}))
        for cost in (False, {}, dict(amount=1), dict(currency="USD"),
                     dict(amount=True, currency="USD"), dict(amount="1", currency="USD"),
                     dict(amount=1, currency=3), dict(amount=1e300, currency="USD")):
            malformed.append(dict(valid, cost=cost))
        cases = [(notification(update), "acp_malformed") for update in malformed]
        cases += [(dict(notification(valid), result={}), "acp_malformed"),
                  (dict(notification(valid), error={}), "acp_malformed"),
                  (notification(dict(valid, cost=dict(amount=1, currency="USD",
                                                      _meta=dict(useG1Credits=True)))), "credit_overages_enabled"),
                  (notification(dict(valid, _meta=dict(useG1Credits=True))), "credit_overages_enabled"),
                  (notification(dict(valid, _meta=dict(currentModelId="other"))), "acp_model_mismatch")]
        for phase in ("usage_pre", "usage_turn"):
            wrong_session = "acp_malformed" if phase == "usage_pre" else "acp_invalid_session"
            for frame, code in cases + [(notification(valid, "other"), wrong_session)]:
                submitted = []
                with self.subTest(phase=phase, frame=frame):
                    # 1e400 is valid JSON and overflows the decoder's binary float.
                    mode = phase + ":" + json.dumps(frame).replace("1e+300", "1e400") + "\n"
                    with self.assertRaisesRegex(Blocked, code):
                        self.execute(mode, account=None, submitted=lambda: not submitted.append(True))
                    self.assertEqual(submitted, [] if phase == "usage_pre" else [True])

    def test_personal_checks_pipe_before_marking_and_sending_prompt(self):
        for when in ("authorization", "submission", "partial", "stalled"):
            with self.subTest(when=when):
                incoming, writer = os.pipe()
                reader, outgoing = os.pipe()
                pipe_writer = self.enterContext(os.fdopen(writer, "wb", buffering=0))
                self.addCleanup(os.close, reader)
                process = SimpleNamespace(stdin=self.enterContext(os.fdopen(outgoing, "wb")),
                                          stdout=self.enterContext(os.fdopen(incoming, "rb")), root=Path("/project"))

                def queue(**message):
                    os.write(writer, (json.dumps(dict(jsonrpc="2.0", **message)) + "\n").encode())

                queue(id=1, result=dict(protocolVersion=1, agentInfo=dict(name="Antigravity ACP Server",
                                                                          version="1.6.1")))
                queue(id=2, result=dict(sessionId="one", models=dict(currentModelId="gemini-4-neon-high"),
                                        modes=dict(currentModeId="default")))
                submitted = []
                checks = []

                def contradict():
                    queue(method="session/update", params=dict(sessionId="one", update=dict(
                        sessionUpdate="usage_update", size=99, used=3)))
                    queue(method="session/update", params=dict(sessionId="one", update=dict(
                        sessionUpdate="settings_update", useG1Credits=True)))

                def authorize():
                    checks.append(True)
                    if len(checks) == 2:
                        if when == "authorization":
                            contradict()
                        elif when in ("partial", "stalled"):
                            os.write(writer, b'{"jsonrpc":')
                            if when == "partial":
                                pipe_writer.close()
                    return True

                def mark():
                    submitted.append(True)
                    if when == "submission":
                        contradict()
                    return True

                reason = {"partial": "acp_incomplete", "stalled": "acp_timeout"}.get(when, "credit_overages_enabled")
                with self.assertRaisesRegex(Blocked, reason):
                    run_turn(process, Destination("antigravity", None, "gemini-4-neon-high"),
                             Package(b"review", {}, "", "", {}), authorize, mark, 0.2 if when == "stalled" else 2)
                self.assertEqual(submitted, [True] if when == "submission" else [])
                os.set_blocking(reader, False)
                self.assertNotIn(b"session/prompt", os.read(reader, 4096))

    def test_personal_response_and_permission_metadata(self):
        before = ("init_envelope", "session_envelope")
        for mode in before + ("permission_envelope", "permission_params", "final_envelope"):
            submitted = []
            with self.subTest(mode=mode):
                with self.assertRaisesRegex(Blocked, "credit_overages_enabled"):
                    self.execute(mode, account=None, submitted=lambda: not submitted.append(True))
                self.assertEqual(submitted, [] if mode in before else [True])

    def test_one_turn(self):
        reply = self.execute("normal")
        self.assertEqual(reply.text, "first second")
        self.assertEqual(reply.observed_reads, ("a", "b"))
        self.assertEqual(reply.status, "end_turn")

    def test_chunk_heartbeat_and_permission_checks(self):
        full, cheap = [], []
        self.execute("normal", authorized=lambda: not full.append(True),
                     heartbeat=lambda: not cheap.append(True))
        self.assertEqual(len(full), 10)  # initialization, prompt twice and seven permission requests
        self.assertGreater(len(cheap), 2)

    def test_failures(self):
        for mode in ("model", "session", "eof", "quota", "malformed", "empty", "cancelled", "conflict"):
            with self.subTest(mode=mode), self.assertRaises(Blocked):
                self.execute(mode)

    def test_protocol_version_requires_integer(self):
        for mode in ("protocol_bool", "protocol_float"):
            with self.subTest(mode=mode), self.assertRaisesRegex(Blocked, "acp_protocol_version"):
                self.execute(mode, submitted=lambda: self.fail("unexpected submission"))

    def test_default_mode_precedes_submission(self):
        for mode in ("mode_missing", "mode_unsafe", "mode_malformed", "mode_duplicate", "mode_conflict"):
            with self.subTest(mode=mode), self.assertRaisesRegex(Blocked, "acp_mode_mismatch"):
                self.execute(mode, submitted=lambda: self.fail("unexpected submission"))
        for mode in ("mode_options", "mode_both"):
            self.assertEqual(self.execute(mode).text, "first second")

    def test_mode_category_alone_cannot_establish_default(self):
        for mode, expected_submissions in (("mode_category_only", []),
                                           ("mode_update_category_only", [True])):
            submitted = []
            with self.subTest(mode=mode):
                with self.assertRaisesRegex(Blocked, "acp_mode_mismatch"):
                    self.execute(mode, submitted=lambda: not submitted.append(True))
                self.assertEqual(submitted, expected_submissions)

    def test_matching_model_selection(self):
        for mode in ("normal", "pre:full", "pre:split", "update:split"):
            with self.subTest(mode=mode):
                self.assertEqual(self.execute(mode).model, "gemini-4-neon-high")

    def test_model_selection_errors_respect_submission_boundary(self):
        for phase in ("pre", "update"):
            cases = ["family_wrong", "effort_wrong", "malformed", "ambiguous", "duplicate"]
            if phase == "update":
                cases.append("missing")
            for case in cases:
                submitted = []
                with self.subTest(phase=phase, case=case):
                    with self.assertRaisesRegex(Blocked, "acp_model_mismatch"):
                        self.execute(f"{phase}:{case}", submitted=lambda: not submitted.append(True))
                    self.assertEqual(submitted, [True] if phase == "update" else [])

    def test_mode_updates_cannot_switch(self):
        for mode in ("mode_change", "mode_config_change", "mode_config_missing", "mode_config_duplicate"):
            with self.subTest(mode=mode), self.assertRaisesRegex(Blocked, "acp_mode_mismatch"):
                self.execute(mode)
        for mode in ("mode_update_default", "mode_config_default"):
            self.assertEqual(self.execute(mode).text, "first second")

    def test_mode_updates_with_id_are_malformed(self):
        for mode in ("mode_change_with_id", "mode_config_change_with_id"):
            with self.subTest(mode=mode):
                with self.assertRaises(Blocked) as error:
                    self.execute(mode)
                self.assertEqual(error.exception.code, "acp_malformed")

    def test_withdrawal_mid_turn(self):
        grant = True
        read = _Transport.receive

        def withdraw(transport):
            nonlocal grant
            message = read(transport)
            if message.get("method") == "session/request_permission":
                grant = False
            return message

        with patch.object(_Transport, "receive", withdraw), self.assertRaises(Blocked) as error:
            self.execute("normal", authorized=lambda: grant)
        self.assertEqual(error.exception.code, "authorization_withdrawn")

    def test_slow_success(self):
        clock = 0

        def submit():
            nonlocal clock
            clock += 211
            return True

        with patch("crossreview.acp.time.monotonic", lambda: clock):
            reply = self.execute("normal", submitted=submit, timeout=300)
        self.assertEqual(reply.text, "first second")

    def test_blocked_write(self):
        with self.assertRaises(Blocked) as error:
            self.execute("blocked_write", prompt=b"x" * 1000000, timeout=0.3)
        self.assertEqual(error.exception.code, "acp_timeout")

    def test_strict_transport(self):
        for mode, code in (("duplicate_json", "acp_malformed"),
                           ("oversized", "acp_oversized"),
                           ("duplicate_id", "acp_malformed"),
                           ("invalid_id", "acp_malformed")):
            with self.subTest(mode=mode), patch("crossreview.acp.MAX_FRAME", 512):
                with self.assertRaises(Blocked) as error:
                    self.execute(mode)
                self.assertEqual(error.exception.code, code)

    def test_permission_conflicts(self):
        for mode, code in (("duplicate_options", "acp_invalid_permission"),
                           ("malformed_options", "acp_invalid_permission"),
                           ("permission_conflict", "acp_conflict")):
            with self.subTest(mode=mode):
                with self.assertRaises(Blocked) as error:
                    self.execute(mode)
                self.assertEqual(error.exception.code, code)
        self.assertEqual(self.execute("unknown_path").observed_reads, ("a", "b"))

    def test_permission_requires_complete_correlated_metadata(self):
        with self.subTest(mode="missing_call_id"):
            with self.assertRaises(Blocked) as error:
                self.execute("missing_call_id")
            self.assertEqual(error.exception.code, "acp_malformed")
        with self.subTest(mode="omitted_locations"):
            self.assertEqual(self.execute("omitted_locations").observed_reads, ("a", "b"))
