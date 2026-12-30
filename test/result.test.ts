import assert from "node:assert/strict";
import { test } from "node:test";
import { classify, withMarker } from "../src/result.ts";

const m = "CROSSREVIEW_DONE_00000000-0000-4000-8000-000000000001";
const q = "⚠ RESOURCE_EXHAUSTED (code 429): Individual quota reached.";

test("the transport instruction follows the original brief and names the marker once", () => {
  const brief = "Review the diff.\n  Include a verdict.";
  assert.ok(withMarker(brief, m, "review").startsWith(brief + "\n\n"));
  const prompt = withMarker(brief, m, "review");
  assert.equal(prompt.split(m).length, 2);
  assert.ok(prompt.endsWith("\n" + m));
});

test("the transport suffix assigns review directly and prohibits further delegation", () => {
  const brief = "  Review the diff.\n";
  const prompt = withMarker(brief, m, "review");
  assert.ok(prompt.startsWith(brief));
  const suffix = prompt.slice(brief.length);
  assert.match(suffix, /you are the assigned reviewer/iu);
  assert.match(suffix, /perform the review yourself.*do not delegate/iu);
});

test("a negative verdict is a completed review", () => {
  assert.deepEqual(classify("Needs fixes\n" + m + "\n", "end_turn", m, "review"),
    {status: "ok", agent: "antigravity", output: "Needs fixes"});
});

test("terminal quota discards partial findings", () => {
  assert.deepEqual(classify("partial\n" + q, "end_turn", m, "review"),
    {status: "quota_exhausted", agent: "antigravity", detail: q});
});

test("cancellation takes precedence over quota and completion", () => {
  assert.equal(classify(q, "cancelled", m, "review").status, "error");
  assert.equal(classify("Approved\n" + m, "cancelled", m, "review").status, "error");
});

test("a completed report can discuss quota and contain a Superpowers warning", () => {
  assert.equal(classify("⚠️ Cannot verify from diff\n" + q + "\n" + m, "end_turn", m, "review").status, "ok");
  const review = "⚠️ Cannot verify from diff\r\n\r\n  Retry HTTP 429\r\n" + q;
  assert.deepEqual(classify(review + "\r\n" + m, "end_turn", m, "review"),
    { status: "ok", agent: "antigravity", output: review });
});

test("quota with reset information on the final nonblank CRLF line", () => {
  const text = "partial\r\n" + q + " Resets in 2 hours.\r\n\r\n";
  assert.deepEqual(classify(text, "end_turn", m, "review"),
    { status: "quota_exhausted", agent: "antigravity", detail: q });
});

test("a closed example does not hide a subsequent quota warning", () => {
  const text = "```text\n" + q + "\n```\n" + q;
  assert.equal(classify(text, "end_turn", m, "review").status, "quota_exhausted");
});

for (const [name, text] of [
  ["empty text", ""],
  ["marker alone", m],
  ["blank report", "  \n" + m],
  ["wrong marker", "Approved\nCROSSREVIEW_DONE_other"],
  ["duplicate marker", "Approved\n" + m + "\n" + m],
  ["marker inside prose", "Approved " + m],
  ["marker inside prose and on final line", "Saw " + m + "\n" + m],
  ["trailing text", "Approved\n" + m + "\nMore"],
  ["generic 429", "⚠ RESOURCE_EXHAUSTED (code 429): Temporary capacity problem."],
  ["bare 429", "429"],
  ["invalid parameter warning", "⚠ INVALID_ARGUMENT (code 400)"],
  ["executor warning", "⚠ failed to construct executor: plan model not specified; you must specify a valid model"],
  ["blockquoted quota", "> " + q],
  ["quoted quota", '"' + q + '"'],
  ["indented code example", "    " + q],
  ["unclosed backtick fence", "```text\n" + q],
  ["unclosed tilde fence", "~~~\n" + q],
  ["shorter fence inside a longer fence", "````\n```\n" + q],
  ["nonbreaking space after a closing delimiter", "```\n```\u00a0\n" + q],
  ["truncated report", "Needs fixes\nPartial finding"],
  ["nonterminal quota", q + "\nPartial finding"],
]) {
  test("rejects " + name + " without returning a review", () => {
    const result = classify(text, "end_turn", m, "review");
    assert.equal(result.status, "error");
    assert.equal("output" in result, false);
  });
}
