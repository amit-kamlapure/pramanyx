/**
 * A picture of what the person sees, taken in their own browser (2026-12-03, the user: "I want a preview of the actual
 * dashboards here inside each dashboard tile.. not blank component structures..").
 *
 * The page is copied with every element's computed style written onto it — the theme's variables resolved, so the copy
 * looks as the page does — a chart drawn on a <canvas> carried as its own picture, and the copy drawn through an SVG's
 * foreignObject onto a canvas, scaled to a card's size. Nothing is fetched: a picture from elsewhere is left out (it
 * would bar the canvas from being read), so a preview is never refused for the page's own images.
 */

/** The width a preview is drawn at: a card's picture, crisp on a sharp screen, never the page at full size. */
export const PREVIEW_WIDTH = 720;

const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "OBJECT", "EMBED"]);

/** The copy of `from` with every element's computed style written on it, its canvases as pictures. */
function styledCopy(from: Element): Element | null {
  if (SKIP.has(from.tagName) || from.hasAttribute("data-private-metric")) return null;
  if (from instanceof HTMLCanvasElement) {
    const img = document.createElement("img");
    try { img.src = from.toDataURL("image/png"); } catch { return null; }
    img.setAttribute("style", inlineStyle(from));
    return img;
  }
  if (from instanceof HTMLImageElement && from.src && !sameOrigin(from.src)) {
    const blank = document.createElement("div");
    blank.setAttribute("style", inlineStyle(from));
    return blank;
  }
  const to = from.cloneNode(false) as Element;
  if (to instanceof HTMLElement || to instanceof SVGElement) to.setAttribute("style", inlineStyle(from));
  if (from instanceof HTMLInputElement) to.setAttribute("value", from.value);
  for (const child of Array.from(from.childNodes)) {
    if (child.nodeType === Node.TEXT_NODE) to.appendChild(child.cloneNode(false));
    else if (child.nodeType === Node.ELEMENT_NODE) {
      const copied = styledCopy(child as Element);
      if (copied) to.appendChild(copied);
    }
  }
  return to;
}

function inlineStyle(el: Element): string {
  const cs = getComputedStyle(el);
  let out = "";
  for (let i = 0; i < cs.length; i++) {
    const name = cs[i];
    // what moves or waits draws nothing in a still picture
    if (name.startsWith("transition") || name.startsWith("animation")) continue;
    out += `${name}:${cs.getPropertyValue(name)};`;
  }
  return out;
}

function sameOrigin(src: string): boolean {
  if (src.startsWith("data:") || src.startsWith("blob:")) return true;
  try { return new URL(src, location.href).origin === location.origin; } catch { return false; }
}

/** A JPEG of `el` as it is drawn now — its top, at a card's proportions (`aspect` = width / height) — or null when the
 *  browser will not draw it. */
export async function snapshot(el: HTMLElement, aspect = 16 / 9, width = PREVIEW_WIDTH): Promise<Blob | null> {
  const box = el.getBoundingClientRect();
  if (!box.width || !box.height) return null;
  const w = Math.ceil(box.width);
  const h = Math.ceil(Math.min(box.height, box.width / aspect));
  const copy = styledCopy(el);
  if (!copy) return null;
  (copy as HTMLElement).style.margin = "0";
  const wrap = document.createElement("div");
  wrap.setAttribute("xmlns", "http://www.w3.org/1999/xhtml");
  wrap.setAttribute("style", `width:${w}px;height:${h}px;overflow:hidden;background:${getComputedStyle(document.body).backgroundColor}`);
  wrap.appendChild(copy);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><foreignObject x="0" y="0" width="100%" height="100%">${
    new XMLSerializer().serializeToString(wrap)}</foreignObject></svg>`;
  const img = new Image();
  img.decoding = "async";
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  try { await img.decode(); } catch { return null; }
  const scale = width / w;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  return new Promise(resolve => {
    try { canvas.toBlob(b => resolve(b), "image/jpeg", 0.72); } catch { resolve(null); }
  });
}
