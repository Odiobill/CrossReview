"""Offline scripted ACP peer. No provider, Git or network access."""
import json
import os
import sys
import time


def receive():
    return json.loads(sys.stdin.readline())


def send(**message):
    send_frame(json.dumps({"jsonrpc": "2.0", **message}) + "\n")


def send_frame(frame):
    midpoint = len(frame) // 2
    sys.stdout.write(frame[:midpoint])
    sys.stdout.flush()
    sys.stdout.write(frame[midpoint:])
    sys.stdout.flush()


def result(request, *, envelope=None, **value):
    send(id=request["id"], result=value, **(envelope or {}))


def run(mode="normal"):
    paid = {"_meta": {"settings": {"useG1Credits": True}}}
    request = receive()
    assert request["method"] == "initialize"
    info = {"name": "Antigravity ACP Server", "version": "1.6.1"}
    identity = {
        "no_server": {}, "bad_server": {"agentInfo": []},
        "other_server": {"agentInfo": dict(info, name="other")},
        "no_version": {"agentInfo": {"name": info["name"]}},
        "old": {"agentInfo": dict(info, version="1.5.30")},
        "digits": {"agentInfo": dict(info, version="１.6.1")},
        "suffix": {"agentInfo": dict(info, version="1.6.1-1")},
        "init_option": {"agentInfo": info, "configOptions": [{"id": "useG1Credits", "currentValue": True}]},
        "init_paid": {"agentInfo": info, "useG1Credits": True},
    }.get(mode, {"agentInfo": info})
    result(request, protocolVersion={"protocol_bool": True, "protocol_float": 1.0}.get(mode, 1),
           envelope=paid if mode == "init_envelope" else None, **identity)
    request = receive()
    assert request["method"] == "session/new"
    options = [{"id": "mode", "currentValue": "default"}]
    metadata = {
        "mode_missing": {}, "mode_unsafe": {"modes": {"currentModeId": "auto"}},
        "mode_malformed": {"configOptions": None},
        "mode_duplicate": {"configOptions": options * 2},
        "mode_conflict": {"configOptions": options, "modes": {"currentModeId": "auto"}},
        "mode_category_only": {"configOptions": [
            {"id": "other", "category": "mode", "currentValue": "default"}]},
        "mode_options": {"configOptions": options},
        "mode_both": {"configOptions": options, "modes": {"currentModeId": "default"}},
    }.get(mode, {"modes": {"currentModeId": "default"}})
    metadata.update({
        "nested_paid": {"_meta": {"settings": {"useG1Credits": True}}},
        "nested_model": {"settings": {"_meta": {"models": {"currentModelId": "wrong"}}}},
        "session_effort": {"thought_level": "low"},
        "meta_server": {"_meta": {"agentInfo": dict(info, name="other")}},
        "session_server": {"agentInfo": dict(info, name="other")},
        "session_version": {"agentInfo": dict(info, version="1.6.2")},
        "session_paid": {"useG1Credits": True},
        "session_settings": {"settings": {"useG1Credits": True}},
        "option_paid": {"configOptions": options + [{"id": "useG1Credits", "currentValue": True}]},
        "paid_off": {"useG1Credits": False},
    }.get(mode, {}))
    model = {"id": "family", "category": "model", "currentValue": "gemini-4-neon"}
    effort = {"id": "thought_level", "currentValue": "high"}
    selections = {
        "split": [model, effort],
        "full": [{"id": "model", "currentValue": "gemini-4-neon-high"}],
        "family_wrong": [dict(model, currentValue="wrong"), effort],
        "effort_wrong": [model, dict(effort, currentValue="low")],
        "malformed": [dict(model, currentValue={}), effort],
        "ambiguous": [dict(model, id="thought_level")],
        "duplicate": [model, dict(model, id="second"), effort],
        "missing": [model],
    }
    phase, _, case = mode.partition(":")
    if phase in ("pre", "update"):
        metadata["configOptions"] = options + selections[case if phase == "pre" else "split"]
    session = dict(sessionId="session", models={
        "currentModelId": "wrong" if mode == "model" else "gemini-4-neon-high"}, **metadata)
    if phase in ("usage_pre", "usage_fragment"):
        response = dict(jsonrpc="2.0", id=request["id"], result=session)
        prefix = case[:12] if phase == "usage_fragment" else case
        os.write(1, (json.dumps(response) + "\n" + prefix).encode())
        if phase == "usage_fragment":
            time.sleep(0.1)
            os.write(1, case[12:].encode())
    elif phase == "queued":
        update = {
            "paid": dict(sessionUpdate="settings_update", **paid),
            "model": dict(sessionUpdate="current_model_update", currentModelId="other"),
            "ambiguous": dict(sessionUpdate="current_model_update"),
            "commands": dict(sessionUpdate="available_commands_update", availableCommands=[]),
        }[case]
        response = dict(jsonrpc="2.0", id=2, result=session)
        notification = dict(jsonrpc="2.0", method="session/update",
                            params=dict(sessionId="session", update=update))
        os.write(1, (json.dumps(response) + "\n" + json.dumps(notification) + "\n").encode())
    else:
        result(request, envelope=paid if mode == "session_envelope" else None, **session)
    if mode == "blocked_write":
        time.sleep(10)
        return
    request = receive()
    assert request["method"] == "session/prompt"
    if phase == "usage_turn":
        send_frame(case)
    updates = {
        "nested_update": {"sessionUpdate": "session_info_update", "_meta": {"settings": {"useG1Credits": True}}},
        "untrusted_content": {"sessionUpdate": "agent_message_chunk",
                              "content": {"type": "text", "text": "example", "_meta": {"useG1Credits": True}}},
        "update_paid": {"sessionUpdate": "settings_update", "useG1Credits": True},
        "update_server": {"sessionUpdate": "session_info_update", "agentInfo": dict(info, version="1.6.2")},
        "update_nested": {"sessionUpdate": "session_info_update", "models": {"currentModelId": "wrong"}},
        "update_config": {"sessionUpdate": "session_info_update",
                          "configOptions": [{"id": "thought_level", "currentValue": "low"}]},
        "malformed_model": {"sessionUpdate": "current_model_update"},
        "update_model": {"sessionUpdate": "current_model_update", "currentModelId": "wrong"},
        "update_option_paid": {"sessionUpdate": "config_option_update",
                               "configOptions": options + [{"id": "useG1Credits", "currentValue": True}]},
        "mode_change": {"sessionUpdate": "current_mode_update", "currentModeId": "auto"},
        "mode_config_change": {"sessionUpdate": "config_option_update",
                               "configOptions": [{"id": "mode", "currentValue": "auto"}]},
        "mode_update_category_only": {"sessionUpdate": "config_option_update", "configOptions": [
            {"id": "other", "category": "mode", "currentValue": "default"}]},
        "mode_config_missing": {"sessionUpdate": "config_option_update", "configOptions": []},
        "mode_config_duplicate": {"sessionUpdate": "config_option_update", "configOptions": options * 2},
        "mode_update_default": {"sessionUpdate": "current_mode_update", "currentModeId": "default"},
        "mode_config_default": {"sessionUpdate": "config_option_update", "configOptions": options},
    }
    if mode in ("mode_change_with_id", "mode_config_change_with_id"):
        send(id=99, method="session/update", params={"sessionId": "session",
             "update": updates[mode.removesuffix("_with_id")]})
        assert receive()["error"]["code"] == -32601
    if phase == "update":
        updates[mode] = {"sessionUpdate": "config_option_update",
                         "configOptions": options + selections[case]}
    if mode in ("params_paid", "envelope_paid"):
        meta = {"settings": {"useG1Credits": True}}
        params = {"sessionId": "session", "update": {"sessionUpdate": "session_info_update"}}
        if mode == "params_paid":
            params["_meta"] = meta
        send(method="session/update", params=params, _meta=meta if mode == "envelope_paid" else {})
    if mode in updates:
        send(method="session/update", params={"sessionId": "session", "update": updates[mode]})
    if mode == "eof":
        return
    if mode == "quota":
        send(id=request["id"], error={"code": -32000, "message": "quota"})
        return
    if mode == "malformed":
        print("{", flush=True)
        return
    if mode == "duplicate_json":
        print('{"jsonrpc":"2.0","method":"other","method":"fs/read_text_file","id":100,"params":{"sessionId":"session"}}', flush=True)
        receive()
    if mode == "oversized":
        send(method="session/update", params={"sessionId": "session", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "x" * 600}}})
    if mode in ("duplicate_id", "invalid_id"):
        for _ in range(2):
            send(id=900 if mode == "duplicate_id" else True, method="fs/read_text_file",
                 params={"sessionId": "session"})
            receive()
    if mode == "permission_conflict":
        send(method="session/update", params={"sessionId": "session", "update": {
            "sessionUpdate": "tool_call", "toolCallId": "tool", "kind": "write", "rawInput": {"path": "a"}}})
    if mode == "omitted_locations":
        send(method="session/update", params={"sessionId": "session", "update": {
            "sessionUpdate": "tool_call", "toolCallId": "tool", "kind": "read",
            "rawInput": {"path": "a"}, "locations": [{"path": "/etc/passwd"}]}})
    if mode in ("duplicate_options", "malformed_options", "permission_conflict", "unknown_path", "missing_call_id", "omitted_locations"):
        options = [{"kind": "allow_once", "optionId": "allow_once"},
                   {"kind": "reject_once", "optionId": "reject_once"}]
        if mode == "duplicate_options":
            options.append({"kind": "allow_always", "optionId": "allow_once"})
        if mode == "malformed_options":
            options.append({"kind": "allow_always"})
        raw = {"path": "a"}
        if mode == "unknown_path":
            raw["otherPaths"] = ["/etc/passwd"]
        call = {"kind": "read", "toolCallId": "tool", "rawInput": raw}
        if mode == "missing_call_id":
            del call["toolCallId"]
        send(id=99, method="session/request_permission", params={"sessionId": "session",
             "toolCall": call, "options": options})
        if mode in ("unknown_path", "omitted_locations"):
            assert receive()["result"]["outcome"]["optionId"] == "reject_once"
        else:
            receive()
            send(method="session/update", params={"sessionId": "session", "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "unexpected"}}})
            result(request, stopReason="end_turn")
            return
    requests = [
        ("read", {"path": "/project/a"}, [{"path": "a"}], "allow_once"),
        ("read", {"path": "a"}, [], "reject_once"),
        ("read", {"path": "a", "Path": "/etc/passwd"}, [], "reject_once"),
        ("write", {"path": "b"}, [], "reject_once"),
        ("execute", {"path": "b"}, [], "reject_once"),
        ("read", {"filePath": "b"}, [{"path": "/etc/passwd"}], "reject_once"),
        ("read", {"file_path": "b", "AbsolutePath": "/project/b"}, [], "allow_once"),
    ]
    for i, (kind, raw, locations, decision) in enumerate(requests):
        params = {
            "sessionId": "session", "toolCall": {"kind": kind, "toolCallId": "call-" + str(i), "rawInput": raw,
                                                      "locations": locations},
            "options": [{"kind": "allow_once", "optionId": "allow_once"},
                        {"kind": "reject_once", "optionId": "reject_once"}]}
        if mode == "permission_params":
            params.update(paid)
        if mode == "untrusted_content":
            params["toolCall"]["rawOutput"] = paid
        send(id=100+i, method="session/request_permission", params=params,
             **(paid if mode == "permission_envelope" else {}))
        assert receive()["result"]["outcome"]["optionId"] == decision
    send(id=900, method="fs/read_text_file", params={"sessionId": "session", "path": "a"})
    assert receive()["error"]["code"] == -32601
    if mode == "conflict":
        send(method="session/update", params={"sessionId": "session",
            "update": {"sessionUpdate": "tool_call", "toolCallId": "tool",
                       "kind": "write", "rawInput": {"path": "a"}}})
        send(method="session/update", params={"sessionId": "session",
            "update": {"sessionUpdate": "tool_call_update", "toolCallId": "tool",
                       "kind": "read"}})
        return
    if mode != "empty":
        for chunk in ("first ", "second"):
            send(method="session/update", params={
                "sessionId": "other" if mode == "session" else "session",
                "update": {"sessionUpdate": "agent_message_chunk",
                           "content": {"type": "text", "text": chunk}}})
    result(request, envelope=paid if mode == "final_envelope" else None,
           stopReason="cancelled" if mode == "cancelled" else "end_turn")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "normal")
