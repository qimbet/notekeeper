import * as esbuild from "esbuild";
import { cpSync, mkdirSync } from "node:fs";

const out = process.argv[2];
await esbuild.build({ entryPoints: ["src/main.js"], bundle: true, minify: true, format: "iife",
  target: "safari17", outfile: `${out}/app.js`, logLevel: "warning" });
for (const f of ["index.html", "style.css", "theme-load.js"]) cpSync(`src/${f}`, `${out}/${f}`);
mkdirSync(`${out}/katex`, { recursive: true });
cpSync("node_modules/katex/dist/katex.min.css", `${out}/katex/katex.min.css`);
cpSync("node_modules/katex/dist/fonts", `${out}/katex/fonts`, { recursive: true });
