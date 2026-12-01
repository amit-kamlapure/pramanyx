// The app's three faces, for the coworker's page (the user, 2026-11-30: "can we finally have a common font size across
// the platform and coworker?"). The app serves Inter, Source Sans 3 and JetBrains Mono itself (next/font, self-hosted at
// build); the coworker's page had none of them, so its shell and its answer card fell back to the system face, and the
// same 13px read as another size. This copies the very files the app serves — found through the app's own @font-face
// rules in its build output, nothing downloaded — into the brand plugin under fixed names, which its host serves at
// /pramanyx-fonts and its head rows declare. Without the app built, nothing is copied and the system face stands.
//
//   node coworker/fonts.mjs <web dir> <out dir>
import { copyFileSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join } from "node:path";

export const FACES = { "Inter": "inter.woff2", "Source Sans 3": "source-sans-3.woff2", "JetBrains Mono": "jetbrains-mono.woff2" };

function walk(dir, out = []) {
  let names = [];
  try { names = readdirSync(dir); } catch { return out; }
  for (const name of names) {
    const p = join(dir, name);
    let st;
    try { st = statSync(p); } catch { continue; }
    if (st.isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

/** The Latin file of each face the app's stylesheets declare: `{family: url}`. */
export function latinFaces(css) {
  const found = {};
  for (const block of css.match(/@font-face\s*\{[^}]*\}/g) || []) {
    const family = (block.match(/font-family:\s*['"]?([^;'"]+)['"]?/) || [])[1];
    const url = (block.match(/url\(([^)]+)\)/) || [])[1];
    if (!family || !url || !(family in FACES) || found[family]) continue;
    // the Latin subset, the one a page needs — written U+0000-00FF by webpack's build, U+0-FF or the wildcard U+?? by
    // Turbopack's
    if (!/unicode-range:[^;]*U\+(?:0+-0*FF|\?\?)(?![0-9A-F?])/i.test(block)) continue;
    found[family] = url.replace(/['"]/g, "");
  }
  return found;
}

export function copyFaces(webDir, outDir) {
  const built = join(webDir, ".next");
  if (!existsSync(built)) return { copied: [], why: "the app is not built (no web/.next)" };
  const files = walk(built);
  const css = files.filter((f) => f.endsWith(".css")).map((f) => readFileSync(f, "utf8")).join("\n");
  const faces = latinFaces(css);
  const byName = new Map(files.filter((f) => f.endsWith(".woff2")).map((f) => [basename(f), f]));
  mkdirSync(outDir, { recursive: true });
  const copied = [];
  for (const [family, url] of Object.entries(faces)) {
    const source = byName.get(basename(url));
    if (!source) continue;
    copyFileSync(source, join(outDir, FACES[family]));
    copied.push(family);
  }
  return { copied, why: copied.length ? "" : "no face of the app's was found in its build output" };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const [, , webDir, outDir] = process.argv;
  const { copied, why } = copyFaces(webDir, outDir);
  console.log(copied.length ? `fonts: copied ${copied.join(", ")}` : `fonts: none copied — ${why}; the system face stands`);
}
