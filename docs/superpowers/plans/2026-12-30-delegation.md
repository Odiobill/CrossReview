# CrossReview 0.3.0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add explicit Antigravity tasks and two optional workflow examples while preserving automatic independent reviews.

**Architecture:** Share the ACP runner across two strict MCP tools. Keep authorization guidance in the hook and tool descriptions, and conversation state in Codex.

**Tech Stack:** Node.js 24, TypeScript, MCP and ACP SDKs, Zod, esbuild, node:test.

**Spec:** docs/superpowers/specs/2026-12-30-delegation-design.md

## Global Constraints

- Linux, Node.js 24, Git, signed-in agy, existing dependencies and local marketplace packaging. Keep review as the only preapproved tool.
- Delegate only on an explicit user request or through an explicitly invoked delegation skill. Preserve 0.2.2 review behavior.
- One fresh process and session per call. No automatic task fallback, new providers, persistent state or analytics.

## Review Focus

- A task containing the word review must still receive the task role.
- A terminal quota warning after partial task output must discard the partial text.
- A rejected or malformed task must never expose private diagnostics.
- Concurrent review and task calls must cancel independently.
- A mention of Antigravity or an implicitly matched skill must not authorize work.

---

### Task 1: Expose explicit delegation alongside review

**Files:** src/{review,execute,result,server}.ts, test/{server,package,review}.test.ts, plugin/hooks/route.mjs, plugin/.codex-plugin/plugin.json, package{,-lock}.json, plugin/server.mjs.

**Interfaces:** Consume existing ACP and strict input schema. Produce `delegate({prompt, cwd}, signal?)` and MCP `delegate`. Success is `{status:"ok", agent:"antigravity", output:string}`, quota is `{status:"quota_exhausted", agent:"antigravity", detail:string}`, error is `{status:"error", detail:string}`. Preserve review types and entry point.

- [ ] **Step 1: Test the bundle and routing.** Expect version 0.3.0 and exactly review and delegate. Exercise invalid requests for both. In a linked checkout pass a task mentioning review, assert verbatim prefix, task-only suffix, unique marker and fresh session. Check structured and text output against the fake.
```ts
assert.deepEqual(result.structuredContent, {status:"ok", agent:"antigravity", output:"Needs fixes"});
assert.doesNotMatch(JSON.stringify(quota), /partial|reviewer/);
assert.doesNotMatch(JSON.stringify(failure), /SECRET|PROMPT_SENTINEL/);
```
Mix both tools in cancellation and EOF tests. Assert hook distinguishes explicit invocation from mention, keeps review fallback and stops on task failure.
- [ ] **Step 2:** Run `npm test`. Expected failures for missing delegate, version and routing.
- [ ] **Step 3:** Extract `execute(kind: "review" | "delegate", input: ReviewInput, signal?: AbortSignal)` in src/execute.ts. Share validation, session, classification and cleanup. Adapt role, diagnostics and result shape at the boundaries. Register both tools with the same strict schema, keeping only review preapproved. Add separate task instructions and scope review notices to reviews. Bump all package versions.
- [ ] **Step 4:** Run `npm run check && npm test`. Expected clean types and all tests passing including original review cases.
- [ ] **Step 5:** Commit source, tests, hook, version files and regenerated server with `git commit -m "Add explicit Antigravity delegation through the shared ACP runner"` after staging those paths.

### Task 2: Ship two explicit skills and the 0.3.0 guide

**Files:** plugin/skills/{second-opinion,consensus}/{SKILL.md,agents/openai.yaml}, plugin/.codex-plugin/plugin.json, test/package.test.ts, live/hosts.mjs, README.md, docs/index.html, docs/releases/0.3.0.md, plugin/server.mjs.

**Interfaces:** Consume Task 1's delegate contract and hook. Produce plugin skills second-opinion and consensus plus instructions for custom skills.

- [ ] **Step 1:** Test packaged examples, availability after installation in disposable profiles and the release links. Check bounds and explicit-only policy for both examples.
```ts
assert.equal(manifest.skills, "./skills/");
assert.match(policy, /allow_implicit_invocation: false/);
assert.match(skill, /crossreview\.delegate/);
assert.match(consensus, /at most three/i);
```
- [ ] **Step 2:** Run `node --test test/package.test.ts`. Expected failure on missing skills.
- [ ] **Step 3:** Write analysis-only examples. One independent answer for second-opinion, up to three calls for consensus with explicit context, early agreement, dissent and failure handling. Register the skills, update listing and release docs. Show a direct example, a skill invocation and a custom skill recipe. Document unrestricted access, approval, possible edits after failures, task result semantics, review fallback and upgrade trust.
- [ ] **Step 4:** Run `npm run check && npm test && node live/hosts.mjs`. Expected green suite and CLI/app-server fixture passes. Inspect generated bundle and working tree for unrelated changes.
- [ ] **Step 5:** Stage the task paths and commit with `git commit -m "Ship explicit second-opinion and consensus examples for CrossReview 0.3.0"`.
