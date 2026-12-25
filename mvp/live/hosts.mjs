import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { buffer } from "node:stream/consumers";
import { zstdDecompressSync } from "node:zlib";

const market = resolve(import.meta.dirname, "../market");
const plugin = "agy-review@crossreview-mvp";
const bundled = "/usr/lib/chatgpt/resources/codex";
const codex = execFileSync("which", ["codex"], { encoding: "utf8" }).trim();
const rule = JSON.parse(execFileSync(process.execPath, [resolve(market, "plugin/hooks/route.mjs")],
  { encoding: "utf8", timeout: 5000 })).hookSpecificOutput.additionalContext;
const root = mkdtempSync("/tmp/agy-host-");
const cwd = resolve(root, "review checkout");
const home = resolve(root, "codex");
const config = resolve(home, "config.toml");
const installed = resolve(home, "plugins/cache/crossreview-mvp/agy-review/0.1.0/hooks");
const env = { HOME: root, CODEX_HOME: home, PATH: root, SHELL: "/bin/sh" };
const prompt = "Review the fixture.";
let requests = [];
let state;

const fixture = createServer(async (req, res) => {
  const bytes = await buffer(req);
  const body = req.headers["content-encoding"] === "zstd" ? zstdDecompressSync(bytes) : bytes;
  requests.push(JSON.parse(body));
  const response = { id: "resp_" + requests.length };
  const item = state === "trusted" && requests.length === 1
    ? { type: "function_call", namespace: "mcp__agy_review", name: "review",
        arguments: JSON.stringify({ prompt, cwd }), call_id: "test_1" }
    : { type: "message", id: "m1", role: "assistant", content: [{ type: "output_text", text: "done" }] };
  res.writeHead(200, { "content-type": "text/event-stream" });
  function event(type, data) {
    res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`);
  }
  event("response.created", { response });
  event("response.output_item.done", { item });
  event("response.completed", { response: { ...response, status: "completed" } });
  res.end();
});

async function turn(app) {
  requests = [];
  const args = app ? ["app-server", "--stdio"] : ["exec", "--ephemeral", "--json", prompt];
  const child = spawn(app ? bundled : codex, args, { env, cwd, timeout: 30000, killSignal: "SIGKILL" });
  const closed = once(child, "close");
  if (!app) child.stdin.end();
  child.stderr.resume();
  let hook;
  let completed = false;
  const runs = [];
  const send = (method, params, id) => child.stdin.write(JSON.stringify({ method, params, id }) + "\n");
  if (app) send("initialize", { clientInfo: { name: "probe", version: "0.1" },
    capabilities: { experimentalApi: true } }, 1);
  try {
    let threadId;
    for await (const line of createInterface({ input: child.stdout })) {
      const { id, result, error, method, params, type } = JSON.parse(line);
      if (error) throw Error(error.message);
      if (id === 1) {
        send("initialized", {});
        send("thread/start", { cwd, ephemeral: true, sandbox: "workspace-write", approvalPolicy: "never" }, 2);
      } else if (id === 2) {
        threadId = result.thread.id;
        send("hooks/list", { threadId }, 3);
      } else if (id === 3) {
        [hook] = result.data.flatMap(entry => entry.hooks).filter(entry => entry.pluginId === plugin);
        if (state === "disabled") assert.equal(hook, undefined);
        else assert.equal(hook?.sourcePath, resolve(installed, "hooks.json"));
        send("turn/start", { threadId, input: [{ type: "text", text: prompt, text_elements: [] }] }, 4);
      } else if (method === "hook/completed") runs.push(params.run);
      else if (method === "turn/completed") {
        assert.equal(params.turn.status, "completed");
        completed = true;
        break;
      } else if (type === "turn.completed") completed = true;
    }
  } finally {
    child.stdin.end();
    if (app) child.kill();
    const [code] = await closed;
    if (!app) assert.equal(code, 0);
  }
  assert.ok(completed, "Codex turn did not finish");
  if (app) {
    const expected = { untrusted: [], trusted: ["completed"], changed: ["failed"], disabled: [] };
    assert.deepEqual(runs.map(run => run.status), expected[state]);
    if (state === "trusted") assert.ok(JSON.stringify(runs[0].entries).includes("Reviewed by Antigravity."));
  }
  assert.equal(requests.length, state === "trusted" ? 2 : 1);
  const input = JSON.stringify(requests[0].input);
  if (state === "trusted") assert.ok(input.includes(JSON.stringify(rule).slice(1, -1)));
  else assert.ok(!input.includes("Reviewed by Antigravity."));
  assert.equal(JSON.stringify(requests[0].tools).includes("mcp__agy_review"), state !== "disabled");
  if (state === "trusted") {
    const output = requests[1].input.find(item => item.type === "function_call_output" && item.call_id === "test_1");
    assert.ok(JSON.stringify(output?.output ?? "").includes("Needs fixes"));
  }
  console.log("PASS", app ? "app-server" : "exec", state);
  return hook;
}

try {
  mkdirSync(home);
  mkdirSync(cwd);
  for (const [file, target] of Object.entries({
    node: process.execPath, agy: resolve(import.meta.dirname, "../test/fake-agy.mjs"),
    bwrap: "/usr/bin/bwrap", git: "/usr/bin/git", sh: "/bin/sh", bash: "/bin/bash"
  })) symlinkSync(target, resolve(root, file));
  const options = { env, cwd, timeout: 20000, stdio: "pipe" };
  execFileSync("git", ["init", "-q"], options);
  writeFileSync(resolve(cwd, "mode"), "ok");
  fixture.listen(0, "127.0.0.1");
  await once(fixture, "listening");
  writeFileSync(config, `model_provider = "local_fixture"
model = "gpt-5.4"
[model_providers.local_fixture]
name = "local_fixture"
base_url = "http://127.0.0.1:${fixture.address().port}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
`);
  execFileSync(codex, ["plugin", "marketplace", "add", market], options);
  execFileSync(codex, ["plugin", "add", plugin], options);
  for (state of ["untrusted", "trusted", "changed", "disabled"]) {
    const hook = await turn(true);
    await turn(false);
    if (state === "untrusted") {
      assert.equal(hook.trustStatus, "untrusted");
      assert.match(hook.currentHash, /^sha256:[a-f0-9]{64}(?:\/sha256:[a-f0-9]{64})?$/);
      appendFileSync(config, `\n[hooks.state."${hook.key}"]\ntrusted_hash = "${hook.currentHash}"\n`);
    } else if (state === "trusted") {
      const route = resolve(installed, "route.mjs");
      assert.equal(realpathSync(route), route);
      appendFileSync(route, "\n");
    } else if (state === "changed") {
      writeFileSync(config, readFileSync(config, "utf8").replace("enabled = true", "enabled = false"));
    }
  }
} finally {
  fixture.close();
  rmSync(root, { recursive: true, force: true });
}
