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

function enableCopy(copy, source) {
  if (!navigator.clipboard?.writeText) return;
  const label = copy.textContent;
  let reset;
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(source.textContent);
      copy.textContent = "Copied!";
    } catch {
      window.getSelection().selectAllChildren(source);
      copy.textContent = "Select and copy";
    }
    clearTimeout(reset);
    reset = setTimeout(() => { copy.textContent = label; }, 2500);
  });
}
enableCopy(byId("copy"), byId("commands"));

// Keep every example readable when JavaScript is unavailable.
const choices = byId("choices");
const examples = document.querySelectorAll(".examples article");
examples.forEach((example, index) => {
  const title = example.querySelector(".file");
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = title.lastChild.textContent.trim();
  button.setAttribute("aria-controls", example.id);
  button.setAttribute("aria-pressed", index === 0);
  example.hidden = index !== 0;
  button.addEventListener("click", () => {
    for (const choice of choices.children) choice.setAttribute("aria-pressed", choice === button);
    for (const panel of examples) panel.hidden = panel !== example;
  });
  choices.append(button);

  const copy = document.createElement("button");
  copy.type = "button";
  copy.textContent = "Copy prompt";
  copy.hidden = true;
  title.append(copy);
  enableCopy(copy, example.querySelector(".terminal p"));
});
choices.hidden = false;
