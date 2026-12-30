import { test, type TestContext } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, existsSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { setTimeout as delay } from "node:timers/promises";
import { review } from "../src/review.ts";

function fixture(t: TestContext) {
  const root = mkdtempSync(join(tmpdir(), "review test "));
  const env = process.env;
  process.env = { ...env };
  t.after(() => {
    process.env = env;
    rmSync(root, { recursive: true, force: true });
  });
  symlinkSync("/usr/bin/git", join(root, "git"));
  symlinkSync(process.execPath, join(root, "node"));
  symlinkSync(new URL("./fake-agy.mjs", import.meta.url), join(root, "agy"));
  process.env.PATH = root;
  process.env.CROSSREVIEW_TIMEOUT_SEC = "1";
  const git = (...args: string[]) => execFileSync("/usr/bin/git", args, { cwd: root, env });
  git("init", "-q");
  git("-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgSign=false", "commit", "-qm", "base", "--allow-empty");
  return (mode: string) => {
    const cwd = join(root, "linked " + mode);
    git("worktree", "add", "-q", "--detach", cwd);
    writeFileSync(join(cwd, "mode"), mode);
    return { cwd, prompt: "  PROMPT\nreview this \n" };
  };
}

function events({ cwd }: { cwd: string }) {
  const file = join(cwd, "events");
  return existsSync(file) ? readFileSync(file, "utf8").trim().split("\n").map(line => JSON.parse(line)) : [];
}

function reaped(input: { cwd: string }) {
  const logs = events(input);
  assert.equal(logs.filter(e => e.pid).length, 1);
  const [{ pid, group }] = logs;
  assert.equal(group, pid);
  assert.throws(() => process.kill(-group, 0), { code: "ESRCH" });
  return logs;
}

test("fresh calls preserve linked worktrees and briefs and isolate only the requested agent text", async t => {
  const make = fixture(t);
  const calls = [make("success"), make("delay")];
  const prompts = await Promise.all(calls.map(async input => {
    assert.deepEqual(await review(input), { status: "ok", reviewer: "antigravity", review: "Needs fixes" });
    const [launch, init, session, prompt, ...extra] = reaped(input);
    assert.deepEqual(launch.args, ["acp", "--dangerously-skip-permissions"]);
    assert.equal(launch.cwd, input.cwd);
    assert.deepEqual([init.method, session.method, prompt.method, ...extra], ["initialize", "session/new", "session/prompt"]);
    assert.deepEqual(init.params, { protocolVersion: 1, clientCapabilities: {} });
    assert.deepEqual(session.params, { cwd: input.cwd, mcpServers: [] });
    const text = prompt.params.prompt[0].text;
    assert.ok(text.startsWith(input.prompt + "\n\n"));
    const marker = text.split("\n").at(-1);
    assert.match(marker, /^CROSSREVIEW_DONE_[\da-f-]{36}$/);
    return { marker, session: prompt.params.sessionId };
  }));
  assert.notEqual(prompts[0].marker, prompts[1].marker);
  assert.notEqual(prompts[0].session, prompts[1].session);
});

test("only an explicit file auth opt-in overrides agy's storage choice for that child", async t => {
  const make = fixture(t);
  delete process.env.AGY_CLI_FORCE_FILE_TOKEN_STORAGE;
  delete process.env.CROSSREVIEW_AGY_FILE_AUTH;
  for (const [mode, expected] of [["default", undefined], ["1", "true"], ["0", undefined],
    ["true", undefined]] as const) {
    if (mode !== "default") process.env.CROSSREVIEW_AGY_FILE_AUTH = mode;
    const input = make(mode);
    assert.equal((await review(input)).status, "ok");
    assert.equal(reaped(input)[0].fileAuth, expected);
    assert.equal(process.env.AGY_CLI_FORCE_FILE_TOKEN_STORAGE, undefined);
  }
});

test("split terminal quota after partial findings does not poison the next call", async t => {
  const make = fixture(t);
  const quota = make("quota"), next = make("success");
  const result = await review(quota);
  assert.equal(result.status, "quota_exhausted");
  assert.doesNotMatch(JSON.stringify(result), /partial/);
  reaped(quota);
  assert.equal((await review(next)).status, "ok");
  reaped(next);
});

test("invalid inputs, timeout settings and prior cancellation never launch agy", async t => {
  const input = fixture(t)("success");
  const plain = join(input.cwd, "plain");
  mkdirSync(plain);
  writeFileSync(join(plain, "mode"), "success");
  assert.equal((await review({ ...input, cwd: plain })).status, "error");
  assert.deepEqual(events({ cwd: plain }), []);
  for (const change of [{ prompt: " \n" }, { cwd: "." }, { cwd: input.cwd + "/absent" }, { cwd: input.cwd + "/mode" }]) {
    assert.equal((await review({ ...input, ...change })).status, "error");
  }
  assert.equal((await review(input, AbortSignal.abort())).status, "error");
  for (const value of ["", "0", "1.5", "1e2", "1801", "abc"]) {
    process.env.CROSSREVIEW_TIMEOUT_SEC = value;
    assert.equal((await review(input)).status, "error");
  }
  assert.deepEqual(events(input), []);
});

test("stale worktree pointers and empty Git directories never launch agy", async t => {
  const input = fixture(t)("success");
  const marker = join(input.cwd, ".git");
  process.env.GIT_DIR = join(input.cwd, "..", ".git");
  process.env.GIT_WORK_TREE = input.cwd;
  writeFileSync(marker, "gitdir: ../.git/worktrees/missing\n");
  assert.equal((await review(input)).status, "error");
  assert.deepEqual(events(input), []);
  rmSync(marker);
  mkdirSync(marker);
  assert.equal((await review(input)).status, "error");
  assert.deepEqual(events(input), []);
});

test("ACP receives the supplied path even when Git resolves a symlink", async t => {
  const input = fixture(t)("success");
  const cwd = join(input.cwd, "..", "alias");
  symlinkSync(input.cwd, cwd);
  assert.equal((await review({ ...input, cwd })).status, "ok");
  assert.equal(reaped(input)[2].params.cwd, cwd);
});

test("missing executable returns a launch error", async t => {
  const input = fixture(t)("success");
  symlinkSync("/usr/bin/git", join(input.cwd, "git"));
  process.env.PATH = input.cwd;
  assert.deepEqual(await review(input), { status: "error", detail: "Could not launch agy." });
});

test("malformed response, auth rejection, invalid arguments, crash and EOF fail closed", async t => {
  const make = fixture(t);
  await Promise.all(["invalid", "auth", "invalid-args", "crash", "eof"].map(async mode => {
    const input = make(mode);
    const outcome = await review(input);
    assert.equal(outcome.status, "error", mode);
    if (mode === "auth") assert.match(outcome.detail, /authentication/i);
    assert.doesNotMatch(JSON.stringify(outcome), /SECRET|PROMPT|Needs fixes|timeout|timed out/i);
    reaped(input);
  }));
});

test("one-second deadline covers initialization, wins over late end_turn and escalates after TERM", async t => {
  const make = fixture(t);
  const inputs = ["hang-init", "late", "ignore", "delay"].map(make);
  const start = Date.now();
  const results = await Promise.all(inputs.map(input => review(input)));
  assert.deepEqual(results.map(r => r.status), ["error", "error", "error", "ok"]);
  assert.ok(Date.now() - start >= 2900 && Date.now() - start < 5500);
  inputs.forEach(reaped);
  assert.equal(events(inputs[1]).at(-1).signal, "TERM");
  assert.equal(events(inputs[2]).at(-1).signal, "TERM");
});

test("abort during prompt terminates the child and its descendant promptly", async t => {
  const input = fixture(t)("descendant");
  process.env.CROSSREVIEW_TIMEOUT_SEC = "5";
  const controller = new AbortController();
  const pending = review(input, controller.signal);
  for (let i = 0; i < 100 && !events(input).at(-1)?.descendant; i++) await delay(10);
  const pid = events(input).at(-1)?.descendant;
  controller.abort();
  const start = Date.now();
  assert.equal((await pending).status, "error");
  assert.ok(pid && Date.now() - start < 1500);
  reaped(input);
});

test("cancellation during cleanup still prevents approval", async t => {
  const input = fixture(t)("slow-cleanup");
  const controller = new AbortController();
  const pending = review(input, controller.signal);
  for (let i = 0; i < 100 && !events(input).at(-1)?.signal; i++) await delay(10);
  controller.abort();
  assert.equal((await pending).status, "error");
  reaped(input);
});

for (const mode of ["broken-frame", "broken-update"]) {
  test(`a ${mode} between valid chunks invalidates the marked report`, async t => {
    const input = fixture(t)(mode);
    const outcome = await review(input);
    assert.equal(outcome.status, "error");
    assert.doesNotMatch(outcome.detail, /SECRET|Needs fixes|timeout|timed out/i);
    reaped(input);
  });
}

test("an invalid update for another session cannot invalidate this report", async t => {
  const input = fixture(t)("unrelated-update");
  assert.equal((await review(input)).status, "ok");
  reaped(input);
});

test("tasks preserve the linked checkout and prompt without adopting the reviewer role", async t => {
  const make = fixture(t);
  const { delegate } = await import("../src/review.ts");
  const sessions = new Set<string>();
  const markers = new Set<string>();
  for (const mode of ["success", "delay"]) {
    const input = { ...make(mode), prompt: "  Explain the review workflow.\n" };
    assert.deepEqual(await delegate(input), { status: "ok", agent: "antigravity", output: "Needs fixes" });
    const [launch, , session, request] = reaped(input);
    assert.equal(launch.cwd, input.cwd);
    assert.deepEqual(session.params, { cwd: input.cwd, mcpServers: [] });
    const text = request.params.prompt[0].text;
    assert.ok(text.startsWith(input.prompt + "\n\n"));
    const suffix = text.slice(input.prompt.length);
    assert.match(suffix, /perform the task yourself.*do not delegate/iu);
    assert.doesNotMatch(suffix, /\breview|verdict/iu);
    const marker = suffix.split("\n").at(-1);
    assert.match(marker, /^CROSSREVIEW_DONE_[\da-f-]{36}$/);
    markers.add(marker);
    sessions.add(request.params.sessionId);
  }
  assert.equal(markers.size, 2);
  assert.equal(sessions.size, 2);
});
