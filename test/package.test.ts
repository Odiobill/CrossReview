import assert from "node:assert/strict";
import { execSync } from "node:child_process";
import { readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import test from "node:test";

const json = (file: string) => JSON.parse(readFileSync(file, "utf8"));
const root = resolve(import.meta.dirname, "../plugin");

test("local marketplace resolves the bundled server and preapproves only review", () => {
  const market = json(resolve(root, "../.agents/plugins/marketplace.json"));
  assert.equal(market.name, "crossreview");
  assert.equal(market.plugins.length, 1);
  const [plugin] = market.plugins;
  assert.equal(plugin.name, "crossreview");
  assert.deepEqual(plugin.source, { source: "local", path: "./plugin" });
  assert.equal(plugin.policy.authentication, "ON_USE");
  const manifest = json(resolve(root, ".codex-plugin/plugin.json"));
  assert.equal(manifest.name, plugin.name);
  assert.equal(manifest.version, "0.3.0");
  const npm = json(resolve(root, "../package.json"));
  assert.equal(npm.name, manifest.name);
  assert.equal(npm.version, manifest.version);
  assert.equal(manifest.mcpServers, "./.mcp.json");
  assert.equal(manifest.hooks, "./hooks/hooks.json");
  const { mcpServers } = json(resolve(root, manifest.mcpServers));
  assert.deepEqual(Object.keys(mcpServers), ["crossreview"]);
  const server = mcpServers.crossreview;
  assert.equal(server.tool_timeout_sec, 1860);
  assert.deepEqual(server.tools, { review: { approval_mode: "approve" } });
  assert.ok(statSync(resolve(root, server.cwd, server.args[0])).isFile());
});

test("the listing ships both logo variants, useful prompts and project links", () => {
  const manifest = json(resolve(root, ".codex-plugin/plugin.json"));
  const ui = manifest.interface;
  assert.equal(ui.displayName, "CrossReview");
  assert.equal(ui.websiteURL, "https://odiobill.github.io/CrossReview/");
  assert.equal(ui.websiteURL, manifest.homepage);
  assert.equal(ui.supportURL, manifest.repository + "/issues");
  assert.equal(ui.privacyPolicyURL, manifest.homepage + "#access");
  assert.match(ui.longDescription, /without prompting/);
  assert.equal(ui.defaultPrompt.length, 3);
  for (const prompt of ui.defaultPrompt) assert.match(prompt, /separate reviewer/i);
  for (const key of ["logo", "logoDark", "composerIcon", "composerIconDark"]) {
    assert.match(ui[key], /^\.\/assets\/[a-z-]+\.svg$/);
    assert.match(readFileSync(resolve(root, ui[key]), "utf8"), /<svg /);
  }
  assert.notEqual(ui.logo, ui.logoDark);
});

test("the MCP server accepts the SSH hint and the CrossReview file auth opt-in", () => {
  const { crossreview } = json(resolve(root, ".mcp.json")).mcpServers;
  assert.deepEqual(crossreview.env_vars, ["SSH_CLIENT", "CROSSREVIEW_AGY_FILE_AUTH"]);
  assert.equal(crossreview.env, undefined);
});

function startupRule(): string {
  const { hooks } = json(resolve(root, "hooks/hooks.json"));
  const command = 'node "$PLUGIN_ROOT/hooks/route.mjs"';
  assert.deepEqual(hooks, { SessionStart: [{ hooks: [{ type: "command", command }] }] });
  const output = JSON.parse(execSync(command, {
    cwd: tmpdir(), env: { PATH: process.env.PATH, PLUGIN_ROOT: root },
    encoding: "utf8", timeout: 5000,
  }));
  assert.equal(output.hookSpecificOutput.hookEventName, "SessionStart");
  return output.hookSpecificOutput.additionalContext;
}

test("routing excludes controller instructions that could trigger a second dispatch", () => {
  const rule = startupRule();
  assert.match(rule, /reviewer-facing brief unchanged/iu);
  assert.match(rule, /exclude.*orchestration.*dispatch instructions/iu);
});

test("synchronous startup from another directory supplies independent review boundaries", () => {
  const rule = startupRule();
  assert.match(rule, /\bcrossreview\.review\(prompt, cwd\)/u);
  assert.match(rule, /first line.*final answer.*without formatting or paraphrase/iu);
  assert.ok(rule.includes("Reviewed by Antigravity."));
  assert.ok(rule.includes("Antigravity quota exhausted, reviewed natively by Codex."));
  assert.match(rule, /one combined.*specification.*quality/iu);
  assert.match(rule, /re-reviews.*fix diff/iu);
  assert.match(rule, /inline.*self-review.*\/review.*native/iu);
  assert.match(rule, /quota_exhausted.*native reviewer once.*bypass/iu);
  assert.match(rule, /missing tool.*stop.*no native/iu);
});

test("mixed outcomes use separate first-line notices in the final answer", () => {
  const rule = startupRule();
  assert.match(rule, /mixed outcomes.*separate summary for each review.*own notice/iu);
  assert.match(rule, /^Reviewed by Antigravity\.$/mu);
  assert.match(rule, /^Antigravity quota exhausted, reviewed natively by Codex\.$/mu);
  assert.doesNotMatch(rule, /begin every summary/iu);
});

test("startup separates explicitly authorized tasks from automatic review routing", () => {
  const rule = startupRule();
  assert.match(rule, /crossreview\.delegate\(prompt, cwd\)/u);
  assert.match(rule, /explicit.*user.*explicit.*skill/iu);
  assert.match(rule, /mention.*(never|no |do not|does not)/iu);
  assert.match(rule, /task.*quota.*(stop|report).*no native/iu);
});

test("the marketplace ships all three delegation examples for explicit invocation only", () => {
  const manifest = json(resolve(root, ".codex-plugin/plugin.json"));
  assert.equal(manifest.skills, "./skills/");
  for (const name of ["brainstorm", "consensus", "second-opinion"]) {
    const dir = resolve(root, manifest.skills, name);
    const policy = readFileSync(resolve(dir, "agents/openai.yaml"), "utf8");
    assert.match(policy, /^policy:\n  allow_implicit_invocation: false$/m);
    const skill = readFileSync(resolve(dir, "SKILL.md"), "utf8");
    assert.ok(skill.startsWith("---\nname: " + name + "\n"));
    assert.match(skill, /crossreview\.delegate/);
    if (name === "consensus") assert.match(skill, /at most three/i);
  }
  const link = "docs/releases/" + manifest.version + ".md";
  assert.ok(readFileSync(resolve(root, "../README.md"), "utf8").includes("(" + link + ")"));
  assert.ok(statSync(resolve(root, "..", link)).isFile());
});
