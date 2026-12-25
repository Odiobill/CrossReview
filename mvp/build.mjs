import { build } from "esbuild";

await build({
  entryPoints: ["src/server.ts"],
  outfile: "market/plugin/server.mjs",
  bundle: true,
  platform: "node",
  target: "node24",
  format: "esm"
});
