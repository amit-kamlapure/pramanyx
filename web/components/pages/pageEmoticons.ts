import { Extension, InputRule } from "@tiptap/react";

// Keep typing synchronous and independent of the much larger picker catalog.
const faces = new Map([
  [":)", "🙂"], [":-)", "🙂"], ["=)", "🙂"], [";)", "😉"], [";-)", "😉"],
  [":(", "🙁"], [":-(", "🙁"], ["=(", "🙁"], [":'(", "😢"], [":'-(", "😢"],
  [":')", "😂"], [":'-)", "😂"], [":D", "😄"], [":-D", "😄"], ["xD", "😆"], ["XD", "😆"],
  [":P", "😛"], [":-P", "😛"], [":p", "😛"], [":-p", "😛"], [";P", "😜"], [";-P", "😜"],
  [":O", "😮"], [":-O", "😮"], [":o", "😮"], [":-o", "😮"], [":*", "😘"], [":-*", "😘"],
  [":|", "😐"], [":-|", "😐"], [":/", "😕"], [":-/", "😕"], ["8-)", "😎"],
  [">:(", "😠"], [">:-(", "😠"], ["<3", "❤️"], ["</3", "💔"],
]);

// A token may start after whitespace or an opening quote/bracket at a word boundary.
// In particular, neither the :/ in a scheme nor faces inside a path/query qualify.
const alternatives = [...faces.keys()].map(face => face.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
const token = String.raw`(?<!\S)([("'“‘\[]?)(${alternatives})`;
const boundary = String.raw`(?:$|[\s.,!?;:)"'”’\]}…])`;
const followedByBoundary = new RegExp("^" + boundary);
const inText = new RegExp(token + "(?=" + boundary + ")", "g");
const typed = new RegExp(token + "$");
const markers = /(`+|~{3,})/g;

function codeDelimiter(open: string, marker: string) {
  if (!open) return marker;
  return marker === open ? "" : open;
}

export function replaceEmoticons(text: string): string {
  let open = "";
  return text.split(markers).map((part, i) => {
    if (i % 2) {
      open = codeDelimiter(open, part);
      return part;
    }
    if (open) return part;
    return part.replace(inText, (_, prefix: string, face: string) => prefix + faces.get(face));
  }).join("");
}

export const PageEmoticons = Extension.create({
  name: "pageEmoticons",
  addInputRules() {
    return [new InputRule({
      find(text) {
        const match = typed.exec(text);
        if (!match) return null;
        const face = match[2];
        return { index: text.length - face.length, text: face };
      },
      handler({ state, range, match }) {
        const { doc, schema } = state;
        const { from, to } = range;
        const start = doc.resolve(from);
        if (start.parent.type.spec.code) return null;
        for (const mark of [schema.marks.code, schema.marks.link]) {
          if (mark && doc.rangeHasMark(from, to, mark)) return null;
        }
        // Check the text after the cursor as well when editing an existing word.
        const next = doc.resolve(to).nodeAfter;
        if (next?.text && !followedByBoundary.test(next.text)) return null;
        // Markdown inline code is still plain text until its closing backtick arrives.
        const before = start.parent.textBetween(0, start.parentOffset);
        if (before.match(markers)?.reduce(codeDelimiter, "")) return null;
        state.tr.insertText(faces.get(match[0])!, from, to);
      },
    })];
  },
});
