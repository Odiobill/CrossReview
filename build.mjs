import { readFileSync, writeFileSync } from "node:fs";
import { build } from "esbuild";

const { metafile } = await build({
  entryPoints: ["src/server.ts"],
  outfile: "plugin/server.mjs",
  bundle: true,
  platform: "node",
  target: "node24",
  format: "esm",
  metafile: true
});

// Codex installs only plugin/. Ship notices for the packages that contribute code.
const inputs = Object.keys(metafile.outputs["plugin/server.mjs"].inputs);
const packages = new Set();
for (const input of inputs) {
  const match = input.match(/^(.*node_modules\/(?:@[^/]+\/)?[^/]+)\//);
  if (match) packages.add(match[1]);
}
const notices = [readFileSync("LICENSE", "utf8").trimEnd()];
for (const dir of [...packages].sort()) {
  const { name, version } = JSON.parse(readFileSync(`${dir}/package.json`, "utf8"));
  const license = readFileSync(`${dir}/LICENSE`, "utf8").trimEnd();
  notices.push(`${name} ${version}\n\n${license}`);
}
writeFileSync("plugin/LICENSES.txt", notices.join("\n\n-----\n\n") + "\n");
