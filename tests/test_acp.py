import json
import os
import subprocess
import sys
import tracemalloc
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from crossreview.acp import _Transport, _render_permission, run_turn
from crossreview.contracts import Blocked
from crossreview.provider import Destination
from crossreview.screen import Package


def notification(update, session="session"):
    return dict(jsonrpc="2.0", method="session/update", params=dict(sessionId=session, update=update))


ALLOW = dict(kind="allow_once", optionId="once", name="Allow once")
ALWAYS = dict(kind="allow_always", optionId="always", name="Allow always")
OPTIONS = [ALWAYS, ALLOW, dict(kind="reject_once", optionId="no", name="Reject once")]


def permission(ident, call, *, allow=False, options=OPTIONS, session="session"):
    outcome = dict(outcome="selected", optionId="once") if allow else dict(outcome="cancelled")
    return dict(message=dict(id=ident, method="session/request_permission",
                             params=dict(sessionId=session, options=options, toolCall=call)), expect=outcome)


def script(steps, text="done"):
    return "permissions:" + json.dumps(dict(steps=steps, text=text))


class ACPTest(unittest.TestCase):
    def execute(self, mode, authorized=lambda: True, submitted=lambda: True,
                prompt=b"review", timeout=3, heartbeat=None, account="account", **kwargs):
        peer = subprocess.Popen([sys.executable, "-B", "tests/fixtures/acp_peer.py", mode],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        try:
            process = SimpleNamespace(stdin=peer.stdin, stdout=peer.stdout, root=Path("/project"))
            package = Package(prompt, {"a": b"data", "b": b"other"}, "")
            return run_turn(process, Destination("antigravity", account, "gemini-4-neon-high"),
                            package, authorized, submitted, timeout, heartbeat=heartbeat, **kwargs)
        finally:
            peer.kill()
            peer.wait(timeout=2)
            peer.stdin.close()
            peer.stdout.close()

    def test_phase_transition(self):
        for mode in ("drift", "partial", "fragment_drift", "sent", "index"):
            with self.subTest(mode=mode):
                events = []
                send = _Transport.send
                write = os.write

                def sending(transport, message, **kwargs):
                    if message.get("method") == "session/prompt":
                        events.append("writing")
                    return send(transport, message, **kwargs)

                def writing(fd, data):
                    if mode in ("partial", "fragment_drift") and "writing" in events:
                        if "fragment" in events:
                            if mode == "partial":
                                raise BrokenPipeError()
                            return write(fd, data)
                        events.append("fragment")
                        return write(fd, data[:8])
                    return write(fd, data)

                def authorized():
                    if "sent" in events:
                        return "index" not in events
                    if mode == "fragment_drift":
                        return "fragment" not in events
                    return mode != "drift" or "writing" not in events

                def decide(*_):
                    events.append("form")
                    if mode == "index":
                        events.append("index")
                    return "accept"

                steps = [permission(10, dict(toolCallId="run", title="Run tests"), allow=True)]

                def turn():
                    return self.execute(script(steps), account=None, authorized=authorized,
                                        on_sent=lambda: events.append("sent"), ask_permission=decide)

                with patch.object(_Transport, "send", sending), patch("os.write", writing):
                    if mode == "sent":
                        self.assertEqual(turn().text, "done")
                    else:
                        reason = "acp_transport_failed" if mode == "partial" else "authorization_withdrawn"
                        with self.assertRaisesRegex(Blocked, reason):
                            turn()
                if mode in ("sent", "index"):
                    self.assertEqual(events.count('sent'), 1)
                    self.assertEqual(events[:3], ["writing", "sent", "form"])
                else:
                    self.assertNotIn("sent", events)
                    self.assertNotIn("form", events)
                    self.assertEqual("fragment" in events, mode in ("partial", "fragment_drift"))

    def test_personal_session_contract(self):
        for mode in ("normal", "paid_off", "pre:split", "untrusted_content"):
            with self.subTest(mode=mode):
                self.assertIn("first second", self.execute(mode, account=None).text)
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
                             Package(b"review", {}, ""), authorize, mark, 0.2 if when == "stalled" else 2)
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
        self.assertEqual(reply.status, "end_turn")

    def test_chunk_heartbeat(self):
        full, cheap = [], []
        self.execute("normal", authorized=lambda: not full.append(True),
                     heartbeat=lambda: not cheap.append(True))
        self.assertGreaterEqual(len(full), 3)
        self.assertGreater(len(cheap), 2)

    def test_failures(self):
        for mode in ("model", "session", "eof", "quota", "malformed", "empty", "cancelled"):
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

    def test_permissions_are_independent_of_package_and_prior_answers(self):
        forms = []
        answers = iter(("decline", "accept", "cancel", "accept", "accept"))

        def decide(details, deadline, current):
            forms.append(details)
            return next(answers)

        read = dict(toolCallId="read", kind="read", rawInput=dict(path="a"))
        write = dict(toolCallId="write", kind="edit", rawInput=dict(targets=[None, dict(path="unselected")]))
        run = dict(toolCallId="cmd", kind="execute", title="Run tests", rawInput=dict(command="test"))
        steps = [permission(10, read), permission(11, read, allow=True), permission(12, read),
                 permission("external", write, allow=True), permission(14, run, allow=True)]
        reply = self.execute(script(steps), account=None, ask_permission=decide)
        self.assertEqual(reply.text, "done")
        self.assertEqual(len(forms), 5)
        self.assertIn("unselected", forms[3])
        self.assertIn("command", forms[4])

    def test_native_tool_progress_can_change_without_a_form(self):
        call = dict(toolCallId="run", kind="other", rawInput={}, locations=[])
        updated = dict(call, kind="execute", rawInput=dict(command="run"), locations=[dict(path="a")])
        steps = [dict(message=notification(dict(call, sessionUpdate="tool_call"))),
                 dict(message=notification(dict(updated, sessionUpdate="tool_call_update")))]
        self.assertEqual(self.execute(script(steps), account=None).text, "done")
        steps.append(permission("one", dict(toolCallId="run"), allow=True))
        forms = []
        reply = self.execute(script(steps), account=None,
                             ask_permission=lambda details, *_: forms.append(details) or "accept")
        self.assertEqual(reply.text, "done")
        self.assertIn("command", forms[0])
        self.assertIn("locations", forms[0])

    def test_permission_with_no_human_or_no_unambiguous_choice_cancels(self):
        call = dict(toolCallId="read", kind="read", rawInput=dict(path="a"))
        self.assertEqual(self.execute(script([permission(10, call)]), account=None).text, "done")
        choices = [[], [ALWAYS], [ALLOW, dict(ALWAYS, optionId="once")],
                   [ALLOW, dict(ALLOW, optionId="other")], [ALLOW, dict(kind="reject_once")],
                   [ALLOW, dict(kind="unknown", optionId="x")], [dict(ALLOW, optionId=" ")]]
        steps = [permission(10+i, call, options=options) for i, options in enumerate(choices)]
        steps += [permission(50, dict(toolCallId="blank", kind="execute")),
                  permission(51, dict(call, rawInput=dict(path="x" * 10000)))]
        reply = self.execute(script(steps), account=None, ask_permission=lambda *_: self.fail("unsafe choice"))
        self.assertEqual(reply.text, "done")

    def test_locations_alone_cannot_authorize_an_action(self):
        call = dict(toolCallId="edit", kind="edit", locations=[dict(path="a")])
        reply = self.execute(script([permission(10, call)]), account=None,
                             ask_permission=lambda *_: self.fail("path alone cannot authorize an edit"))
        self.assertEqual(reply.text, "done")

    def test_proposed_diff_is_visible_in_full_from_progress_and_permission(self):
        diff = dict(type="diff", path="a", oldText="old", newText="proposed")
        call = dict(toolCallId="edit", title="Update file", content=[diff])
        steps = [dict(message=notification(dict(call, sessionUpdate="tool_call"))),
                 permission(10, dict(toolCallId="edit"), allow=True),
                 permission(11, call, allow=True)]
        forms = []
        self.execute(script(steps), account=None,
                     ask_permission=lambda details, *_: forms.append(json.loads(details)) or "accept")
        self.assertEqual([form.get("content") for form in forms], [[diff], [diff]])

    def test_new_file_permission_shows_the_complete_body_once(self):
        body = 'def test_postage():\n    assert postage(5000, 0) == 0\n'.ljust(2272)
        path = "test_postage.py"
        for key, text in (("content", body), ("CodeContent", body * 5)):
            with self.subTest(key=key):
                raw = {key: text, "path": path, "overwrite": False}
                diff = dict(type="diff", path=path, oldText=None, newText=text, extra="keep")
                call = dict(toolCallId="write", kind="edit", title="Create test", rawInput=raw,
                            locations=[dict(path=path)], content=[diff, dict(type="other", data="also keep")])
                forms = []
                reply = self.execute(script([permission(10, call, allow=True)]), account=None,
                                     ask_permission=lambda details, *_: forms.append(details) or "accept")
                self.assertEqual(reply.text, "done")
                self.assertEqual(len(forms), 1)
                self.assertLessEqual(len(forms[0]), 16384)
                shown = json.loads(forms[0])
                self.assertEqual(shown["rawInput"], raw)
                self.assertEqual(shown["identicalFields"], {"content[0].newText": f"rawInput.{key}"})
                self.assertNotIn("newText", shown["content"][0])
                self.assertEqual(shown["content"][0], dict(type="diff", path=path, oldText=None, extra="keep"))
                self.assertEqual(shown["content"][1], call["content"][1])
                self.assertEqual(shown["locations"], call["locations"])

    def test_distinct_edit_values_and_small_duplicates_are_preserved(self):
        for raw, proposed in (("same", "same"), ("x" * 5000, "x" * 4999 + " ")):
            call = dict(title="Edit", rawInput=dict(content=raw),
                        content=[dict(type="diff", path="a", newText=proposed)])
            shown, reason = _render_permission(call)
            self.assertIsNone(reason)
            self.assertEqual(json.loads(shown), call)

    def test_edit_reference_cannot_displace_details_or_mutate_the_request(self):
        diff = dict(type="diff", path="a", newText="ok", oldText="")
        call = dict(kind="edit", rawInput=dict(content="ok"), content=[diff])
        diff["oldText"] = "x" * (16384 - len(json.dumps(call, indent=2)))
        shown, reason = _render_permission(call)
        self.assertIsNone(reason)
        self.assertEqual(json.loads(shown), call)
        self.assertEqual(diff["newText"], "ok")

    def test_malformed_diff_does_not_get_a_larger_permission_form(self):
        for diff in (dict(type="diff", path="a"), dict(type="diff", path="a", newText="", oldText=False)):
            with self.subTest(diff=diff):
                call = dict(kind="execute", rawInput=dict(command="x" * 4500), content=[diff])
                self.assertEqual(_render_permission(call), (None, "permission_details_too_large"))

    def test_edit_shares_exact_matches_that_expand_when_escaped(self):
        body = "\U0001f601" * 80
        old = "x" * 14500
        diff = dict(type="diff", path="a", oldText=old, newText=body)
        call = dict(title="Edit", rawInput=dict(content=body), content=[diff])
        shown, reason = _render_permission(call)
        self.assertIsNone(reason)
        form = json.loads(shown)
        self.assertEqual(form["rawInput"]["content"], body)
        self.assertEqual(form["content"][0], dict(type="diff", path="a", oldText=old))
        self.assertEqual(form["identicalFields"], {"content[0].newText": "rawInput.content"})
        self.assertEqual(diff["newText"], body)

    def test_permission_limits_apply_to_complete_escaped_json(self):
        for kind, limit in (("read", 4096), ("execute", 4096), ("edit", 16384)):
            with self.subTest(kind=kind):
                call = dict(kind=kind, rawInput=dict(content="\U0001f601" * 300))
                call["rawInput"]["content"] += "x" * (limit - len(json.dumps(call, indent=2)))
                shown, reason = _render_permission(call)
                self.assertIsNone(reason)
                self.assertEqual(len(shown), limit)
                self.assertEqual(json.loads(shown), call)
                call["rawInput"]["content"] += "x"
                self.assertEqual(_render_permission(call), (None, "permission_details_too_large"))

    def test_oversized_edit_cannot_elicit(self):
        call = dict(toolCallId="edit", title="Edit", locations=[dict(path="a")],
                    content=[dict(type="diff", path="a", newText="x" * 16384)])
        reply = self.execute(script([permission(10, call)]), account=None,
                             ask_permission=lambda *_: self.fail("oversized edit"))
        self.assertEqual(reply.text, "done")

    def test_deep_permission_input_stops_formatting_at_the_limit(self):
        raw = ["x"] * 10000
        for _ in range(300):
            raw = [raw]
        # Indentation alone would cost 6 MiB. An escaped scalar also must fit.
        for value in (raw, "\U0001f601" * 150000):
            with self.subTest(kind=type(value).__name__):
                tracemalloc.start()
                try:
                    result = _render_permission(dict(kind="edit", title="Edit", rawInput=value))
                    self.assertEqual(result, (None, "permission_details_too_large"))
                    self.assertLess(tracemalloc.get_traced_memory()[1], 1024 * 1024)
                finally:
                    tracemalloc.stop()

    def test_blank_malformed_or_stale_permission_details_cannot_elicit(self):
        for details in (dict(title="   "), dict(title=["bad"]), dict(rawInput="   "),
                        dict(locations=[{}]), dict(rawInput=True), dict(locations=[dict(path=" ")]),
                        dict(rawInput=[None]), dict(rawInput=dict(args=[None, dict(path=None)])),
                        dict(rawInput=[dict(command="  ")]), dict(rawInput=dict(args=[{}, []]))):
            with self.subTest(details=details):
                call = dict(details, toolCallId="bad", kind="execute")
                self.assertEqual(_render_permission(call), (None, "permission_details_invalid"))
                reply = self.execute(script([permission(10, call)]), account=None,
                                     ask_permission=lambda *_: self.fail("no meaningful details"))
                self.assertEqual(reply.text, "done")
        call = dict(toolCallId="same", kind="execute", title="Run tests")
        steps = [permission(10, call, allow=True), permission(11, dict(toolCallId="same")),
                 permission(12, call, options=[dict(ALLOW, name=False)])]
        forms = []
        reply = self.execute(script(steps), account=None,
                             ask_permission=lambda details, *_: forms.append(details) or "accept")
        self.assertEqual(reply.text, "done")
        self.assertEqual(len(forms), 1)

    def test_completed_native_tool_cannot_supply_a_later_description(self):
        old = dict(toolCallId="shared", title="Previous", sessionUpdate="tool_call")
        completed = dict(old, status="completed")
        steps = [dict(message=notification(old)), dict(message=notification(completed)),
                 permission(10, dict(toolCallId="shared"))]
        reply = self.execute(script(steps), account=None, ask_permission=lambda *_: self.fail("stale details"))
        self.assertEqual(reply.text, "done")

    def test_permission_identifiers_must_match(self):
        call = dict(toolCallId="read", kind="read", rawInput=dict(path="a"))
        for steps, code in (([permission(10, call, session="other")], "acp_invalid_session"),
                            ([permission(10, dict(kind="read"))], "acp_malformed"),
                            ([permission(10, call)] * 2, "acp_malformed")):
            with self.subTest(steps=steps), self.assertRaisesRegex(Blocked, code):
                self.execute(script(steps), account=None)

    def test_late_permission_cannot_authorize(self):
        call = dict(toolCallId="read", kind="read", rawInput=dict(path="a"))
        for reason in ("authorization_withdrawn", "acp_timeout"):
            clock = 0
            grant = True

            def decide(*_):
                nonlocal clock, grant
                if reason == "acp_timeout":
                    clock = 5
                else:
                    grant = False
                return "accept"

            with self.subTest(reason=reason), patch("crossreview.acp.time.monotonic", lambda: clock):
                with self.assertRaisesRegex(Blocked, reason):
                    self.execute(script([permission(10, call, allow=True)]), account=None,
                                 authorized=lambda: grant, heartbeat=lambda: True, ask_permission=decide)
