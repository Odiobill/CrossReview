import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { appendFileSync, cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { resolve } from "node:path";
import { createInterface } from "node:readline";
import { buffer } from "node:stream/consumers";
import { zstdDecompressSync } from "node:zlib";

const market = resolve(import.meta.dirname, "..");
const plugin = "crossreview@crossreview";
const examples = ["brainstorm", "consensus", "second-opinion"];
const codex = execFileSync("which", ["codex"], { encoding: "utf8" }).trim();
const appServer = process.argv.includes("--use-path") ? codex : "/usr/lib/chatgpt/resources/codex";
const version = JSON.parse(readFileSync(resolve(market, "plugin/.codex-plugin/plugin.json"), "utf8")).version;
const rule = JSON.parse(execFileSync(process.execPath, [resolve(market, "plugin/hooks/route.mjs")],
  { encoding: "utf8", timeout: 5000 })).hookSpecificOutput.additionalContext;
const root = mkdtempSync("/tmp/crossreview-host-");
const cwd = resolve(root, "review checkout");
const home = resolve(root, "codex");
const config = resolve(home, "config.toml");
const source = resolve(root, "market");
const installed = resolve(home, "plugins/cache/crossreview/crossreview", version, "hooks");
const env = { HOME: root, CODEX_HOME: home, PATH: root, SHELL: "/bin/sh" };
let prompt;
let tool;
let requests = [];
let state;
const ready = () => ["trusted", "headless", "reinstalled", "renewed"].includes(state);

const fixture = createServer(async (req, res) => {
  const bytes = await buffer(req);
  const body = req.headers["content-encoding"] === "zstd" ? zstdDecompressSync(bytes) : bytes;
  requests.push(JSON.parse(body));
  const response = { id: "resp_" + requests.length };
  const item = ready() && requests.length === 1
    ? { type: "function_call", namespace: "mcp__crossreview", name: tool,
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

async function turn(app, example) {
  requests = [];
  tool = example ? "delegate" : "review";
  prompt = example ? `$crossreview:${example} Should we store our preferences in a file?` : "Review the fixture.";
  const events = resolve(cwd, "events");
  writeFileSync(events, "");
  const args = app ? ["app-server", "--stdio"] : ["exec", "--ephemeral", "--json", prompt];
  const child = spawn(app ? appServer : codex, args, { env, cwd, timeout: 30000, killSignal: "SIGKILL" });
  const closed = once(child, "close");
  if (!app) child.stdin.end();
  child.stderr.resume();
  let hook, packageHook, selected;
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
        send("skills/list", { cwds: [cwd] }, 6);
      } else if (id === 6) {
        const skills = result.data.flatMap(entry => entry.skills).filter(skill => skill.pluginId === plugin);
        assert.deepEqual(skills.filter(skill => skill.enabled).map(skill => skill.name).sort(),
          state === "disabled" ? [] : examples.map(name => "crossreview:" + name));
        selected = skills.find(skill => skill.name === "crossreview:" + example);
        send("hooks/list", { cwds: [cwd] }, 5);
      } else if (id === 5) {
        [packageHook] = result.data.flatMap(entry => entry.hooks).filter(entry => entry.pluginId === plugin);
        send("hooks/list", { threadId }, 3);
      } else if (id === 3) {
        [hook] = result.data.flatMap(entry => entry.hooks).filter(entry => entry.pluginId === plugin);
        if (state === "disabled") assert.equal(hook, undefined);
        else assert.equal(hook?.sourcePath, resolve(installed, "hooks.json"));
        const input = [{ type: "text", text: prompt, text_elements: [] }];
        if (selected) input.push({ type: "skill", name: selected.name, path: selected.path });
        send("turn/start", { threadId, input }, 4);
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
    assert.deepEqual(runs.map(run => run.status), ready() ? ["completed"] : state === "changed" ? ["failed"] : []);
    if (ready()) assert.ok(JSON.stringify(runs[0].entries).includes("Reviewed by Antigravity."));
    if (state === "changed") {
      assert.equal(packageHook.trustStatus, "modified");
      assert.match(JSON.stringify(runs[0].entries), /plugin contents changed.*approval required/i);
    }
  }
  assert.equal(requests.length, ready() ? 2 : 1);
  const input = JSON.stringify(requests[0].input);
  for (const name of examples) {
    const body = readFileSync(resolve(installed, "../skills", name, "SKILL.md"), "utf8");
    const heading = body.match(/^# .+$/m)[0];
    assert.equal(input.includes("crossreview:" + name), name === example, "unexpected skill visibility for " + name);
    assert.equal(input.includes(heading), name === example, "unexpected skill injection for " + name);
  }
  if (ready()) assert.ok(input.includes(JSON.stringify(rule).slice(1, -1)));
  else assert.ok(!input.includes("Reviewed by Antigravity."));
  assert.equal(JSON.stringify(requests[0].tools).includes("mcp__crossreview"), state !== "disabled");
  if (ready()) {
    const output = requests[1].input.find(item => item.type === "function_call_output" && item.call_id === "test_1");
    if (example) {
      // Neither disposable host can approve delegate. agy must never start.
      assert.match(JSON.stringify(output?.output), /requires approval|interactive approval is unavailable/);
      assert.equal(readFileSync(events, "utf8"), "");
      console.log("PASS", app ? "app-server" : "exec", example, "requires approval");
      return;
    }
    assert.ok(JSON.stringify(output?.output ?? "").includes("Needs fixes"));
    const calls = readFileSync(events, "utf8").trim().split("\n").map(line => JSON.parse(line));
    assert.deepEqual(calls.filter(call => call.ssh).map(call => call.ssh),
      [env.SSH_CLIENT ? "forwarded" : "absent"]);
    assert.deepEqual(calls.filter(call => call.pid).map(call => call.fileAuth),
      [state === "headless" ? "true" : undefined]);
  }
  console.log("PASS", app ? "app-server" : "exec", state);
  return { hook, packageHook };
}

try {
  mkdirSync(home);
  mkdirSync(cwd);
  const manifest = ".agents/plugins/marketplace.json";
  cpSync(resolve(market, manifest), resolve(source, manifest));
  cpSync(resolve(market, "plugin"), resolve(source, "plugin"), { recursive: true });
  for (const [file, target] of Object.entries({
    node: process.execPath, agy: resolve(import.meta.dirname, "../test/fake-agy.mjs"),
    bwrap: "/usr/bin/bwrap", git: "/usr/bin/git", sh: "/bin/sh", bash: "/bin/bash"
  })) symlinkSync(target, resolve(root, file));
  const options = { env, cwd, timeout: 20000, stdio: "pipe" };
  execFileSync("git", ["init", "-q"], options);
  writeFileSync(resolve(cwd, "mode"), "host");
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
  execFileSync(codex, ["plugin", "marketplace", "add", source], options);
  execFileSync(codex, ["plugin", "add", plugin], options);
  for (const name of examples) {
    const dir = resolve(installed, "../skills", name);
    assert.ok(readFileSync(resolve(dir, "SKILL.md"), "utf8").includes("name: " + name));
    assert.match(readFileSync(resolve(dir, "agents/openai.yaml"), "utf8"), /allow_implicit_invocation: false/);
  }
  for (state of ["untrusted", "trusted", "headless", "reinstalled", "changed", "renewed", "disabled"]) {
    if (state === "headless") env.CROSSREVIEW_AGY_FILE_AUTH = "1";
    else delete env.CROSSREVIEW_AGY_FILE_AUTH;
    if (state === "reinstalled" || state === "changed") {
      // Only the package contents change. Leave the startup command and script alone.
      if (state === "changed") appendFileSync(resolve(source, "plugin/.mcp.json"), "\n");
      execFileSync(codex, ["plugin", "remove", plugin], options);
      execFileSync(codex, ["plugin", "add", plugin], options);
      env.SSH_CLIENT = "192.0.2.1 54321 22";
    }
    const { hook, packageHook } = await turn(true);
    await turn(false);
    if (state === "trusted") {
      for (const example of examples) {
        await turn(true, example);
        await turn(false, example);
      }
    }
    if (state === "untrusted") {
      // Reproduce an existing installation with only command-level approval.
      assert.equal(hook.trustStatus, "untrusted");
      assert.match(hook.currentHash, /^sha256:[a-f0-9]{64}$/);
      appendFileSync(config, `\n[hooks.state."${hook.key}"]\ntrusted_hash = "${hook.currentHash}"\n`);
    } else if (state === "changed") {
      // Mirror interactive /hooks approval in this disposable profile only.
      const [command, contents] = packageHook.currentHash.split("/");
      assert.equal(command, hook.currentHash);
      assert.match(contents, /^sha256:[a-f0-9]{64}$/);
      const value = `trusted_hash = "${command}"`;
      writeFileSync(config, readFileSync(config, "utf8").replace(value,
        `${value}\ntrusted_content_hash = "${contents}"`));
    } else if (state === "renewed") {
      writeFileSync(config, readFileSync(config, "utf8").replace("enabled = true", "enabled = false"));
    }
  }
} finally {
  fixture.close();
  rmSync(root, { recursive: true, force: true });
}
