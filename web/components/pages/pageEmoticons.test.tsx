// @vitest-environment jsdom
import { Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
import { PageEmoticons, replaceEmoticons } from "./pageEmoticons";

describe("description on blur", () => {
  it("converts whole faces while preserving whitespace, punctuation and existing emoji", () => {
    const result = replaceEmoticons("Hi :)  :-)\n(;-)) :D! :( :'( :P <3 🚀");
    expect(result).toBe("Hi 🙂  🙂\n(😉) 😄! 🙁 😢 😛 ❤️ 🚀");
    expect(replaceEmoticons(result)).toBe(result);
  });

  it("leaves URLs, identifiers, inline code and fenced code intact", () => {
    const text = "https://a.test/:) www.test.io/?q=:-) ftp://b.test/(:D) a:) :Port 10:30\n"
      + "`literal :)` ``a ` :D``\n```js\nconst x = ':-)'\n```";
    expect(replaceEmoticons(text + " :)")).toBe(text + " 🙂");
  });
});

describe("PageEmoticons input rule", () => {
  let editor: Editor;
  afterEach(() => editor.destroy());

  function open(content = "") {
    editor = new Editor({ extensions: [StarterKit, PageEmoticons], content });
    editor.commands.setTextSelection(editor.state.doc.content.size - 1);
  }

  // Use the editor's text-input hook for each keystroke. jsdom doesn't perform native editing.
  function type(text: string) {
    for (const char of text) {
      const { view } = editor;
      const { from, to } = view.state.selection;
      const insert = () => view.state.tr.insertText(char, from, to);
      if (!view.someProp("handleTextInput", handler => handler(view, from, to, char, insert))) {
        view.dispatch(insert());
      }
    }
  }

  it("converts immediately, retains formatting and supports input-rule undo", () => {
    open();
    editor.commands.toggleBold();
    type("Hi :-) <3 ;)");
    expect(editor.getText()).toBe("Hi 🙂 ❤️ 😉");
    expect(editor.getHTML()).toContain("<strong>Hi 🙂 ❤️ 😉</strong>");
    expect(editor.commands.undoInputRule()).toBe(true);
    expect(editor.getText()).toBe("Hi 🙂 ❤️ ;)");
  });

  it("ignores marks, code blocks and unfinished inline code", () => {
    open();
    editor.commands.setCode();
    type(":)");
    expect(editor.getText()).toBe(":)");
    editor.commands.setContent('<p><a href="https://example.com">Link !</a></p>');
    editor.commands.setTextSelection(6);
    expect(editor.isActive("link")).toBe(true);
    type(":-)");
    expect(editor.getText()).toBe("Link :-)!");
    editor.commands.setContent("<pre><code></code></pre>");
    editor.commands.setTextSelection(1);
    type(":D");
    expect(editor.state.doc.firstChild?.textContent).toBe(":D");
    editor.commands.setContent("<p></p>");
    type("`literal :)");
    expect(editor.getText()).toBe("`literal :)");
  });

  it("skips URLs and mid-word edits and never rewrites loaded text", () => {
    open("<p>:) Port</p>");
    editor.commands.setTextSelection(4);
    type(":)");
    expect(editor.getText()).toBe(":) :)Port");
    editor.commands.setTextSelection(editor.state.doc.content.size - 1);
    type(" https://example.com/:) :D");
    expect(editor.getText()).toBe(":) :)Port https://example.com/:) 😄");
  });
});
