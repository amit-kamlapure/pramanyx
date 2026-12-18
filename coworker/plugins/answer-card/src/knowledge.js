/** Keep an explicit private lookup out of the shell's prompt, transcript and tool log.
 * Hand it to the same authenticated conversation frame as other routed questions.
 * Only a connection id crosses the URL. No results return to the host. */
import { knowledgeIntent } from "../../../../web/lib/knowledgeIntent";
import { sessionOf } from "./handoff.js";

function connectionFor(editor, workspace) {
  const session = sessionOf(editor);
  const cwd = workspace?.sessions?.list?.getSnapshot?.()?.byId?.[session]?.cwd || "";
  const filed = /[\\/]connections[\\/]([A-Za-z0-9_-]+)[\\/]?$/.exec(cwd)?.[1];
  if (filed) return filed;
  const choice = document.getElementById("pramanyx-connection")?.value;
  if (choice) return choice;
  try { return localStorage.getItem("pramanyx.coworker.connection") || ""; }
  catch { return ""; }
}

function openLookup(goal, connection, origin) {
  const dialog = document.createElement("dialog");
  dialog.className = "pramanyx-team";
  dialog.setAttribute("aria-label", "Private knowledge search");
  const header = document.createElement("header");
  const label = document.createElement("strong");
  label.textContent = "Private knowledge search";
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "Close";
  close.className = "pramanyx-bar-icon";
  close.style.width = "auto";
  close.style.marginLeft = "auto";
  close.onclick = () => dialog.close();
  header.append(label, close);
  const frame = document.createElement("iframe");
  frame.title = "Knowledge sources";
  frame.referrerPolicy = "origin";
  const params = new URLSearchParams({ conn: connection, shell: location.origin, private: "1" });
  frame.src = origin + "/coworker-chat?" + params;
  const ready = event => {
    if (!dialog.open || event.source !== frame.contentWindow || event.origin !== origin ||
        event.data?.type !== "pramanyx:team-ready" || event.data.connection !== connection) return;
    window.removeEventListener("message", ready);
    frame.contentWindow.postMessage({ type: "pramanyx:team-goal", connection, goal }, origin);
  };
  dialog.addEventListener("close", () => {
    window.removeEventListener("message", ready);
    dialog.remove();
  }, { once: true });
  window.addEventListener("message", ready);
  dialog.append(header, frame);
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function installKnowledgeIntent(workspace, appOrigin) {
  let dialog;
  const submit = event => {
    if (event.type === "keydown" && (event.key !== "Enter" || event.shiftKey || event.isComposing)) return;
    const card = event.target.closest?.("[data-composer-card]");
    const editor = card?.querySelector('[role="textbox"],textarea,[contenteditable="true"]');
    if (!editor || (event.type === "keydown" && !editor.contains(event.target))) return;
    if (event.type === "click" && !event.target.closest?.(
      'button[class*="_primary"],button[type="submit"],button[aria-label="Send"],button[aria-label="Send message"]')) return;
    const goal = (editor.value ?? editor.innerText ?? editor.textContent ?? "").trim();
    if (knowledgeIntent(goal) === null) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (!dialog?.open) dialog = openLookup(goal, connectionFor(editor, workspace), appOrigin());
  };
  const events = ["keydown", "click", "submit"];
  for (const name of events) window.addEventListener(name, submit, true);
  return () => {
    for (const name of events) window.removeEventListener(name, submit, true);
    dialog?.close();
  };
}
