import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const prompt = "PROMPT_SENTINEL";

async function setup(t: TestContext) {
  const root = mkdtempSync(join(tmpdir(), "agy plugin "));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const bundle = join(root, "server.mjs");
  copyFileSync("plugin/server.mjs", bundle);
  symlinkSync(join(import.meta.dirname, "fake-agy.mjs"), join(root, "agy"));
  symlinkSync("/usr/bin/git", join(root, "git"));
  symlinkSync(process.execPath, join(root, "node"));
  const launch = join(root, "launch");
  mkdirSync(launch);
  function worktree(name: string) {
    const cwd = join(root, name);
    execFileSync("git", ["init", "-q", cwd]);
    return cwd;
  }
  const transport = new StdioClientTransport({
    command: process.execPath, args: [bundle], cwd: launch, stderr: "pipe",
    env: { PATH: root, TOKEN: "SECRET" }
  });
  let diagnostics = "";
  transport.stderr!.on("data", chunk => diagnostics += chunk);
  const client = new Client({ name: "test", version: "1" });
  client.onerror = error => diagnostics += error.message;
  t.after(async () => {
    await client.close();
    assert.equal(diagnostics, "");
  });
  await client.connect(transport);
  return { client, worktree };
}

test("advertises review and delegate and rejects invalid requests before launch", async t => {
  const { client, worktree } = await setup(t);
  assert.deepEqual(client.getServerVersion(), { name: "crossreview", version: "0.3.0" });
  const { tools } = await client.listTools();
  assert.deepEqual(tools.map(tool => tool.name).sort(), ["delegate", "review"]);
  const cwd = worktree("main checkout");
  writeFileSync(join(cwd, "mode"), "ok");
  for (const { name, inputSchema: schema } of tools) {
    assert.deepEqual(schema.required?.sort(), ["cwd", "prompt"]);
    assert.deepEqual(Object.keys(schema.properties!).sort(), ["cwd", "prompt"]);
    for (const args of [{ cwd }, { prompt }, { cwd, prompt: 1 }, { cwd, prompt: " " },
      { cwd: ".", prompt }, { cwd, prompt, model: "SECRET" }]) {
      const result = await client.callTool({ name, arguments: args });
      assert.equal(result.isError, true);
      assert.doesNotMatch(JSON.stringify(result), /SECRET|PROMPT_SENTINEL/);
      assert.equal(existsSync(join(cwd, "events")), false);
    }
  }
});

test("returns identical structured and text verdicts, quota and sanitized failures", async t => {
  const { client, worktree } = await setup(t);
  const cwd = worktree("main checkout");
  const cases = {
    ok: { status: "ok", reviewer: "antigravity", review: "Needs fixes" },
    quota: { status: "quota_exhausted", reviewer: "antigravity",
      detail: "⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached." },
    auth: { status: "error", detail: "Antigravity authentication required." }
  };
  for (const [mode, expected] of Object.entries(cases)) {
    writeFileSync(join(cwd, "mode"), mode);
    const result = await client.callTool({ name: "review", arguments: { cwd, prompt } });
    assert.deepEqual(result.structuredContent, expected);
    assert.deepEqual(result.content, [{ type: "text", text: JSON.stringify(expected) }]);
    assert.equal(Boolean(result.isError), expected.status === "error");
    assert.doesNotMatch(JSON.stringify(result), /SECRET|PROMPT_SENTINEL|partial/);
  }
});

test("delegate returns task output, isolated quota and sanitized failures without retries", async t => {
  const { client, worktree } = await setup(t);
  const cwd = worktree("task checkout");
  const cases = {
    ok: { status: "ok", agent: "antigravity", output: "Needs fixes" },
    quota: { status: "quota_exhausted", agent: "antigravity",
      detail: "⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached." },
    auth: { status: "error", detail: "Antigravity authentication required." },
    "invalid-args": { status: "error", detail: "Antigravity returned an incomplete task or invalid completion marker." }
  };
  for (const [mode, expected] of Object.entries(cases)) {
    writeFileSync(join(cwd, "mode"), mode);
    const result = await client.callTool({ name: "delegate", arguments: { cwd, prompt } });
    assert.deepEqual(result.structuredContent, expected);
    assert.deepEqual(result.content, [{ type: "text", text: JSON.stringify(expected) }]);
    assert.equal(Boolean(result.isError), expected.status === "error");
    assert.doesNotMatch(JSON.stringify(result), /SECRET|PROMPT_SENTINEL|partial|reviewer/);
  }
  const starts = readFileSync(join(cwd, "events"), "utf8").trim().split("\n").filter(line => JSON.parse(line).pid);
  assert.equal(starts.length, 4);
});

async function until(condition: () => boolean) {
  for (let i = 0; i < 250; i++) {
    if (condition()) return;
    await delay(20);
  }
  assert.fail("Timed out waiting for child process");
}

test("cancellation reaps one child and stdin closure reaps all remaining children", async t => {
  const { client, worktree } = await setup(t);
  const controller = new AbortController();
  const pids: number[] = [];
  const calls = [];
  for (let i = 0; i < 3; i++) {
    const cwd = worktree("checkout " + i);
    writeFileSync(join(cwd, "mode"), "hang-init");
    const call = client.callTool({ name: i === 1 ? "review" : "delegate", arguments: { cwd, prompt } },
      undefined, { signal: i === 0 ? controller.signal : undefined });
    calls.push(assert.rejects(call));
    const events = join(cwd, "events");
    await until(() => existsSync(events) && readFileSync(events, "utf8").includes("initialize"));
    const pid: number = JSON.parse(readFileSync(events, "utf8").split("\n")[0]).pid;
    pids.push(pid);
  }
  controller.abort();
  await calls[0];
  await until(() => !existsSync(`/proc/${pids[0]}`));
  for (const pid of pids.slice(1)) assert.ok(existsSync(`/proc/${pid}`));
  // SDK escalates to SIGTERM after two seconds. Require cleanup by EOF alone.
  const start = performance.now();
  await client.close();
  assert.ok(performance.now() - start < 2000);
  await Promise.all(calls);
  for (const pid of pids) assert.ok(!existsSync(`/proc/${pid}`));
});
