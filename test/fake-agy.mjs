#!/usr/bin/env node
import { appendFileSync, readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";

const log = event => appendFileSync("events", JSON.stringify(event) + "\n");
const group = Number(readFileSync("/proc/self/stat", "utf8").split(" ")[4]);
log({ pid: process.pid, group, cwd: process.cwd(), args: process.argv.slice(2),
  fileAuth: process.env.AGY_CLI_FORCE_FILE_TOKEN_STORAGE });
const mode = readFileSync("mode", "utf8").trim();
if (mode === "host") {
  // Only record whether the launch received the host fixture's synthetic value.
  log({ ssh: process.env.SSH_CLIENT === undefined ? "absent" :
    process.env.SSH_CLIENT === "192.0.2.1 54321 22" ? "forwarded" : "unexpected" });
}
const sessionId = randomUUID();
const send = data => console.log(JSON.stringify({ jsonrpc: "2.0", ...data }));
const chunk = (text, messageId = "a", session = sessionId, sessionUpdate = "agent_message_chunk") =>
  send({ method: "session/update", params: { sessionId: session, update: {
    sessionUpdate, messageId, content: { type: "text", text }
  } } });

for await (const line of createInterface({ input: process.stdin })) {
  const { method, params, id } = JSON.parse(line);
  log({ method, params });
  const result = result => send({ id, result });
  if (method === "initialize") {
    if (mode === "hang-init") {
      // Bound orphan lifetime if a failing server test leaves stdin open.
      setTimeout(() => process.exit(1), 15_000).unref();
      continue;
    }
    if (mode === "crash") process.exit(2);
    if (mode === "eof") {
      process.stdout.end();
      continue;
    }
    result({ protocolVersion: 1, agentCapabilities: {}, authMethods: [] });
  } else if (method === "session/new") {
    if (mode === "auth") send({ id, error: { code: -32000, message: "SECRET authentication required" } });
    else result({ sessionId });
  } else if (method === "session/prompt") {
    const marker = params.prompt[0].text.split("\n").at(-1);
    const finish = () => result({ stopReason: "end_turn" });
    chunk("private", "a", sessionId, "agent_thought_chunk");
    chunk("other", "a", "unrelated");
    send({ method: "session/update", params: { sessionId, update: {
      sessionUpdate: "tool_call", toolCallId: "tool", title: "Read", rawOutput: "SECRET"
    } } });
    if (mode === "quota") {
      chunk("partial");
      chunk("⚠ RESOURCE_EXHAUSTED (code ", "b");
      chunk("429): Individual quota reached. Reset later.", "b");
    } else if (mode === "invalid-args") {
      chunk("⚠ INVALID_ARGUMENT (code 400): SECRET");
    } else {
      chunk("Needs ");
      if (mode === "broken-frame") console.log("{SECRET");
      if (mode === "broken-update") chunk(42);
      if (mode === "unrelated-update") chunk(42, "a", "other-session");
      chunk("fixes\n" + marker);
    }
    if (mode === "invalid") result({ nonsense: 42 });
    else if (mode === "late") {
      // EOF can arrive before Node dispatches TERM. Keep the event loop alive.
      const hold = setTimeout(() => process.exit(1), 5000);
      process.once("SIGTERM", () => {
        clearTimeout(hold);
        log({ signal: "TERM" });
        finish();
      });
    }
    else if (mode === "slow-cleanup") {
      const hold = setInterval(() => {}, 1000);
      process.on("SIGTERM", () => {
        log({ signal: "TERM" });
        setTimeout(() => clearInterval(hold), 200);
      });
      finish();
    }
    else if (mode === "ignore") {
      process.on("SIGTERM", () => log({ signal: "TERM" }));
      setInterval(() => {}, 1000);
    } else if (mode === "descendant") {
      const child = spawn(process.execPath, ["-e", "setInterval(()=>{},1000)"], { stdio: "ignore" });
      process.on("SIGTERM", () => {});
      child.on("exit", () => process.exit());
      log({ descendant: child.pid });
    } else if (mode === "delay") setTimeout(finish, 200);
    else finish();
  }
}
