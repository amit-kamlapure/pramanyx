"use client";

/**
 * askConfirm / askText — the app's own confirm, in place of the browser's `window.confirm` / `prompt` (audit 2026-12-08,
 * R7a). The browser's dialogs look like another program, cannot be styled or read by a screen reader the way the rest of
 * the app is, and the built-in pane cannot answer them at all, so a delete behind one could not be done there.
 *
 * The toast's idiom: a module-level store and ONE <ConfirmHost/> in the root layout, so any handler can
 * `if (!(await askConfirm({ … }))) return;` with no provider to thread. One question at a time; asking again while one is
 * open answers the first "no". The dialog is the shared one (`components/ui/dialog`); Escape, the corner close and Cancel
 * all answer no.
 */

import { useState, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

export interface ConfirmAsk {
  /** The question, naming what it acts on: "Delete “Weekly revenue”?". */
  title: string;
  /** What happens, and what does not — "It cannot be undone; its runs stay in the audit." */
  body?: string;
  /** The word on the button that does it: "Delete", "Remove", "Run it anyway". */
  confirm?: string;
  /** Drawn red: it removes something. */
  destructive?: boolean;
}

interface Pending extends ConfirmAsk {
  /** A text asked for alongside (the browser's `prompt`), with its label; the answer is the text, or null. */
  text?: { label: string; placeholder?: string; required?: boolean };
  resolve: (answer: boolean | string | null) => void;
}

let current: Pending | null = null;
const listeners = new Set<() => void>();
const emit = () => { for (const l of listeners) l(); };
const subscribe = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; };

function open(p: Pending) {
  current?.resolve(current.text ? null : false);
  current = p;
  emit();
}

function settle(answer: boolean | string | null) {
  const p = current;
  current = null;
  emit();
  p?.resolve(answer);
}

/** Ask in the app; true when the person confirms. */
export function askConfirm(ask: ConfirmAsk): Promise<boolean> {
  return new Promise(resolve => open({ ...ask, resolve: a => resolve(a === true) }));
}

/** Ask for a few words in the app (the browser's `prompt`); the text, "" when left empty, or null when cancelled. */
export function askText(ask: ConfirmAsk & { label: string; placeholder?: string; required?: boolean }): Promise<string | null> {
  const { label, placeholder, required, ...rest } = ask;
  return new Promise(resolve => open({ ...rest, text: { label, placeholder, required },
    resolve: a => resolve(typeof a === "string" ? a : null) }));
}

/** The one place every question asked with `askConfirm` or `askText` is drawn. Mounted once, in the root layout. */
export function ConfirmHost() {
  const ask = useSyncExternalStore(subscribe, () => current, () => null);
  return ask ? <Asked key={`${ask.title}`} ask={ask} /> : null;
}

function Asked({ ask }: { ask: Pending }) {
  const [text, setText] = useState("");
  const blocked = !!ask.text?.required && !text.trim();
  const yes = () => { if (!blocked) settle(ask.text ? text.trim() : true); };
  return (
    <Dialog open onOpenChange={o => { if (!o) settle(ask.text ? null : false); }}>
      <DialogContent data-testid="confirm-dialog" role="alertdialog">
        <DialogHeader>
          <DialogTitle>{ask.title}</DialogTitle>
          {ask.body && <DialogDescription>{ask.body}</DialogDescription>}
        </DialogHeader>
        {ask.text && (
          <Input autoFocus aria-label={ask.text.label} placeholder={ask.text.placeholder} value={text}
            onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); yes(); } }} />
        )}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <Button size="sm" variant="outline" data-testid="confirm-no" onClick={() => settle(ask.text ? null : false)}>Cancel</Button>
          <Button size="sm" variant={ask.destructive ? "destructive" : "outline"} data-testid="confirm-yes" disabled={blocked}
            autoFocus={!ask.text} onClick={yes}>
            {ask.confirm ?? "Confirm"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
