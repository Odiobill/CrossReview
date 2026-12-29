const byId = id => document.getElementById(id);
const toggle = byId("toggle");
const finding = byId("finding");
const original = finding.cloneNode(true);
toggle.hidden = false;
toggle.addEventListener("click", () => {
  const fixed = document.querySelector(".demo").classList.toggle("fixed");
  byId("operator").textContent = fixed ? ">=" : ">";
  byId("who").textContent = fixed ? "Codex fix" : "Antigravity review";
  if (fixed) {
    finding.textContent = "The minimum now qualifies. A new test checks that shipsFree(25, 25) returns true.";
  } else {
    finding.replaceChildren(...original.cloneNode(true).childNodes);
  }
  toggle.textContent = fixed ? "← Back to review" : "Show the fix →";
});

const copy = byId("copy");
const commands = byId("commands");
if (navigator.clipboard?.writeText) {
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(commands.textContent);
      copy.textContent = "Copied!";
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(commands);
      copy.textContent = "Select and copy";
    }
    setTimeout(() => { copy.textContent = "Copy commands"; }, 2500);
  });
}
