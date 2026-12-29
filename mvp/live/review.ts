import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { review } from "../src/review.ts";

const template = readFileSync(join(process.argv[2], "task-reviewer-prompt.md"), "utf8")
  .split("  prompt: |\n")[1]?.split("\n```")[0].replace(/^    /gm, "");
assert.ok(template?.includes("[BRIEF_FILE]") && template.includes("Task quality:"));
const root = mkdtempSync(join(tmpdir(), "crossreview synthetic "));
const cwd = join(root, "review checkout");
const git = (dir: string, ...args: string[]) => execFileSync("git", [
  "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "-c", "commit.gpgSign=false", ...args
], { cwd: dir, encoding: "utf8" }).trim();
const write = (name: string, text: string) => writeFileSync(join(cwd, name), text);
function snapshot() {
  return {
    head: git(cwd, "rev-parse", "HEAD"),
    status: git(cwd, "status", "--porcelain", "--ignored"),
    files: readdirSync(cwd).map(name => [name, readFileSync(join(cwd, name), "utf8")])
  };
}

try {
  git(root, "init", "-q");
  writeFileSync(join(root, ".gitignore"), "brief.md\nreport.md\ndiff.txt\n");
  git(root, "add", ".gitignore");
  git(root, "commit", "-qm", "Prepare synthetic repository");
  const base = git(root, "rev-parse", "HEAD");
  git(root, "worktree", "add", "-q", "--detach", cwd);
  write("brief.md", "Export expired(now, deadline) in deadline.mjs for finite millisecond numbers. " +
    "Return true at or after the deadline, false before. Add Node tests for before, equal and after.\n");

  for (const fixed of [false, true]) {
    const implementation = (op: string) => `export const expired = (now, deadline) => now ${op} deadline;\n`;
    const cases = (fixed ? [9, 10, 11] : [9, 11]).map(now =>
      `test("now is ${now}", () => assert.equal(expired(${now}, 10), ${now >= 10}));`);
    write("deadline.test.mjs", [
      'import { test } from "node:test";',
      'import assert from "node:assert/strict";',
      'import { expired } from "./deadline.mjs";', ...cases, ""
    ].join("\n"));
    const tests = () => execFileSync(process.execPath, ["--test", "deadline.test.mjs"], { cwd, encoding: "utf8" });
    write("deadline.mjs", fixed ? implementation(">") : "export const expired = () => false;\n");
    assert.throws(tests, { status: 1 });
    write("deadline.mjs", implementation(fixed ? ">=" : ">"));
    assert.match(tests(), new RegExp("pass " + cases.length));
    write("report.md", `Implemented expired. node --test deadline.test.mjs failed with ${fixed ? "strict comparison" : "constant false"}, then passed all ${cases.length} tests without warnings.\n`);
    git(cwd, "add", "deadline.mjs", "deadline.test.mjs");
    git(cwd, "commit", "-qm", fixed ? "Correct boundary" : "Implement expired");
    const head = git(cwd, "rev-parse", "HEAD");
    const range = base + ".." + head;
    write("diff.txt", [git(cwd, "log", "--oneline", range), git(cwd, "diff", "--stat", range),
      git(cwd, "diff", range)].join("\n\n") + "\n");
    const prompt = template.replaceAll("[BASE_SHA]", base).replaceAll("[HEAD_SHA]", head)
      .replace("[GLOBAL_CONSTRAINTS]", "Use Node 24, built-in modules only. Review only the synthetic checkout.")
      .replace("[BRIEF_FILE]", join(cwd, "brief.md")).replace("[REPORT_FILE]", join(cwd, "report.md"))
      .replace("[DIFF_FILE]", join(cwd, "diff.txt"));
    assert.doesNotMatch(prompt, /\[[A-Z_]+\]/);
    const before = snapshot();
    const result = await review({ prompt, cwd }, AbortSignal.timeout(180_000));
    assert.deepEqual(snapshot(), before);
    if (result.status !== "ok") throw new Error(result.detail);
    const report = result.review;
    assert.doesNotMatch(report, /CROSSREVIEW_DONE_/);
    for (const section of ["Strengths", "Issues", "Assessment", "Reasoning"]) assert.ok(report.includes(section));
    assert.match(report, fixed ? /✅\s*\**Spec compliant/i : /❌\s*\**Issues found/i);
    assert.match(report, fixed ? /Task quality:[*\s]+Approved/i : /Task quality:[*\s]+Needs fixes/i);
    assert.match(report, /deadline\.mjs:1/);
    if (!fixed) assert.match(report, /equal|now\s*={2,3}\s*deadline/i);
    else assert.match(report, /deadline\.test\.mjs/);
    console.log(fixed ? ">= approved with three boundary tests" : "> rejected for missing equality");
  }
} finally {
  rmSync(root, { recursive: true, force: true });
}
