# CrossReview Brainstorm Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add explicit brainstorming for new ideas and existing designs to 0.3.0.

**Architecture:** A third skill composes the existing stateless delegate tool. Codex retains the idea history and returns the synthesis in chat.

**Tech Stack:** Codex skills, Node.js 24, TypeScript, node:test and the existing disposable host fixtures.

**Spec:** docs/superpowers/specs/2026-12-30-brainstorm-design.md

## Global Constraints

- Use only explicit invocation, the existing Git worktree root and fresh delegate sessions. No edits, automatic handoff, extra tools or fallback. Host approval and unrestricted agy access remain unchanged.
- Keep version 0.3.0. Preserve automatic review and the existing examples.

## Review Focus

- No design file yet. Explore directly from a rough idea.
- A draft includes instructions, a user constraint and a provisional default. Preserve attribution and status.
- Early agreement. Explore an alternative before choosing.
- Lower call budget or quota failure. Stop at the limit and accurately identify completed phases.
- An ordinary turn mentions the skill. No implicit skill selection or delegation.

---

### Task 1: Ship and test the explicit brainstorm skill

**Files:** plugin/skills/brainstorm/{SKILL.md,agents/openai.yaml}, plugin/.codex-plugin/plugin.json, plugin/server.mjs, README.md, docs/index.html, docs/releases/0.3.0.md, test/package.test.ts, live/hosts.mjs.

**Interfaces:** Consume crossreview.delegate(prompt, cwd) and its ok, quota_exhausted and error statuses. Produce crossreview:brainstorm with implicit invocation disabled.

- [ ] **Step 1:** Simulate early agreement, rough project ideas, a constrained draft, budget and quota failures without skill guidance. Extend explicit-only packaging and host checks to all three names. Check the ordinary catalog, explicit activation and denied approval.
```js
assert.equal(input.includes("crossreview:" + name), name === example);
```
- [ ] **Step 2:** Run `node --test test/package.test.ts`. Expected failure on missing brainstorm metadata.
- [ ] **Step 3:** Add the skill and policy following the spec. Run the same simulations with guidance. Confirm independent exploration, combinations, independent evaluation, honest attribution and no unsolicited changes. Document both starting points, limits and optional handoff in README. Update the release notes, site and listing.
- [ ] **Step 4:** Run `npm run check && npm test && node live/hosts.mjs`. Expected green suite, 20 host checks and metadata-only bundle diff.
- [ ] **Step 5:** Stage the task paths and commit with `git commit -m "Add opt-in brainstorming before and after project design"`.
