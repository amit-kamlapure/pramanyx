import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { formatTimestamp } from "@/lib/format";
import { appliedScope, read } from "./data";
import type { Receipt } from "./data";
import s from "./workspace.module.css";

type Edition = {
  title: string;
  note: string;
  next_step: string;
  revision: number;
  at: string;
  mine: boolean;
};
type Book = { versions: Edition[] };

// Keep a person's interpretation separate from the immutable receipt. No model request or publication.
export function Brief({
  answer,
  formatted,
  current,
}: {
  answer: Receipt;
  formatted: string;
  current: boolean;
}) {
  const [open, toggle] = useState(false);
  const [title, rename] = useState(answer.question);
  const [note, edit] = useState("");
  const [next, decide] = useState("");
  const [shared, setShared] = useState(false);
  const [versions, history] = useState<Edition[]>([]);
  const [ready, loaded] = useState(false);
  const [saving, wait] = useState(false);
  const [error, fail] = useState("");
  const [conflict, compare] = useState<Edition>();
  const endpoint =
    "/decision-briefs?" +
    new URLSearchParams({
      connection_id: answer.connection,
      receipt: answer.id,
      shared: String(shared),
    });
  const head = versions[0];
  const dirty =
    title !== (head?.title ?? answer.question) ||
    note !== (head?.note ?? "") ||
    next !== (head?.next_step ?? "");
  function restore(v?: Edition) {
    rename(v?.title ?? answer.question);
    edit(v?.note ?? "");
    decide(v?.next_step ?? "");
  }
  useEffect(() => {
    if (!open || ready) return;
    const controller = new AbortController();
    fail("");
    read<Book>(endpoint, controller.signal)
      .then((book) => {
        if (controller.signal.aborted) return;
        history(book.versions);
        restore(book.versions[0]);
        loaded(true);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(e.message);
      });
    return () => controller.abort();
  }, [endpoint, open, ready]);
  async function saveEdition() {
    wait(true);
    fail("");
    try {
      const book = await read<Book>(endpoint, undefined, {
        title,
        note,
        next_step: next,
        revision: head?.revision ?? 0,
      });
      history(book.versions);
    } catch (e) {
      fail((e as Error).message);
      try {
        const book = await read<Book>(endpoint);
        if (book.versions[0]?.revision > (head?.revision ?? 0)) {
          history(book.versions);
          compare(book.versions[0]);
        }
      } catch {
        /* The editor retains the unsaved draft. */
      }
    } finally {
      wait(false);
    }
  }
  const [slide, present] = useState<number | null>(null);
  const stage = useRef<HTMLDialogElement>(null);
  const presenting = slide !== null;
  useEffect(() => {
    const dialog = stage.current;
    if (!presenting || !dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, [presenting]);
  const peers = answer.peers || [];
  const facts = [
    [
      formatted,
      answer.metric + " · v" + answer.version + " · " + formatTimestamp(answer.time),
      current ? "Matches the approved definition at review time" : "Historical answer · recheck approval",
    ],
    [
      "How it was measured",
      answer.measure || "See executed SQL in the receipt",
      ...(answer.filters || []).map((x) => (typeof x === "string" ? x : JSON.stringify(x))),
      ...appliedScope(answer),
      "Source · " + (answer.tables?.join(", ") || "See receipt"),
    ],
    [
      "Other recorded answers",
      ...peers.map(
        (p) =>
          p.surface +
          " · " +
          (p.value ?? "No scalar") +
          " " +
          (p.unit || "") +
          " · " +
          (p.verdict === "equal"
            ? "Same value"
            : p.verdict === "different"
              ? "Different value"
              : "Unverified") +
          (p.same_plan ? " · Same plan" : " · Check plan") +
          (appliedScope(p).length ? " · " + appliedScope(p).join(", ") : ""),
      ),
      ...(!peers.length ? ["No other surface in the recent sample."] : []),
    ],
  ];
  const evidence =
    "Receipt " +
    answer.id +
    "\nPlan " +
    answer.plan_id +
    (answer.source_version ? "\nSnapshot " + answer.source_version : "");
  function download() {
    const text = [
      title,
      ...facts.map((lines) => lines.join("\n")),
      "Interpretation\n" + (note || "Pending"),
      "Next step\n" + (next || "Pending"),
      evidence,
      ...peers.map((p) => p.surface + " receipt " + p.id),
    ].join("\n\n");
    const href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = href;
    link.download = "decision-brief.txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
  return (
    <>
      <Button variant="secondary" onClick={() => toggle(!open)} aria-expanded={open}>
        {open ? "Close brief" : "Draft brief"}
      </Button>
      {open && (
        <section className={s.box} aria-label="Decision brief" style={{ flexBasis: "100%" }}>
          {slide === null ? (
            <>
              <div className={s.tools}>
                <h2>Decision brief</h2>
                <Button
                  variant="outline"
                  disabled={saving || dirty || !!conflict}
                  onClick={() => {
                    loaded(false);
                    history([]);
                    restore();
                    setShared(!shared);
                  }}
                >
                  {shared ? "Open private draft" : "Open workspace draft"}
                </Button>
                <small role="status">
                  {shared ? "Workspace" : "Private"} · {head ? "Version " + head.revision : "New draft"}
                  {dirty ? " · Unsaved" : ""}
                </small>
              </div>
              <small>
                {shared
                  ? "Editors need their own matching answer, workspace and access policy. Only notes and title are shared."
                  : "Only you can see saved notes. The answer stays attached to its original receipt."}
              </small>
              {error && (
                <p role="alert" className={s.warn}>
                  {error}
                </p>
              )}
              {conflict && (
                <section className={s.box}>
                  <strong>Latest version · {conflict.title}</strong>
                  <p>{conflict.note}</p>
                  <p>{conflict.next_step}</p>
                  <div className={s.tools}>
                    <Button
                      onClick={() => {
                        restore(conflict);
                        compare(undefined);
                        fail("");
                      }}
                    >
                      Use latest
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => {
                        compare(undefined);
                        fail("");
                      }}
                    >
                      Keep my draft
                    </Button>
                  </div>
                </section>
              )}
              <label>
                Title
                <Input
                  disabled={!ready || saving}
                  value={title}
                  onChange={(e) => rename(e.target.value)}
                  maxLength={300}
                />
              </label>
              <div className={s.pair}>
                <label>
                  Interpretation
                  <Textarea
                    aria-label="Interpretation"
                    disabled={!ready || saving}
                    value={note}
                    onChange={(e) => edit(e.target.value)}
                    maxLength={1800}
                  />
                </label>
                <label>
                  Next step
                  <Textarea
                    aria-label="Next step"
                    disabled={!ready || saving}
                    value={next}
                    onChange={(e) => decide(e.target.value)}
                    maxLength={900}
                  />
                </label>
              </div>
              {versions.length > 0 && (
                <details>
                  <summary>Version history · {versions.length}</summary>
                  {versions.map((v) => (
                    <div key={v.revision} className={s.box}>
                      <strong>
                        v{v.revision} · {v.title}
                      </strong>
                      <small>
                        {v.mine ? "You" : "Workspace editor"} · {formatTimestamp(v.at)}
                      </small>
                      <p>{v.note}</p>
                      <p>{v.next_step}</p>
                      <Button variant="outline" disabled={saving || !!conflict} onClick={() => restore(v)}>
                        Load version {v.revision}
                      </Button>
                    </div>
                  ))}
                </details>
              )}
            </>
          ) : (
            <dialog
              className={s.stage}
              ref={stage}
              aria-label="Present brief"
              onCancel={() => present(null)}
              onKeyDown={(e) => {
                if (e.key === "ArrowLeft") present(Math.max(0, slide - 1));
                if (e.key === "ArrowRight") present(Math.min(2, slide + 1));
              }}
            >
              <section aria-live="polite">
                <small>
                  {title} · {slide + 1} / 3
                </small>
                <h1>{facts[slide][0]}</h1>
                {facts[slide].slice(1).map((line, i) => (
                  <p key={i}>{line}</p>
                ))}
                {slide === 0 && note && <p>Interpretation · {note}</p>}
                {slide === 2 && next && <p>Next step · {next}</p>}
                <small>Receipt {answer.id.slice(0, 12)}</small>
              </section>
              <div className={s.tools}>
                <Button onClick={() => present(null)}>Edit brief</Button>
                <Button variant="outline" disabled={!slide} onClick={() => present(slide - 1)}>
                  Previous
                </Button>
                <Button variant="outline" disabled={slide === 2} onClick={() => present(slide + 1)}>
                  Next
                </Button>
              </div>
            </dialog>
          )}
          <div className={s.tools}>
            <Button
              disabled={!ready || !dirty || !title.trim() || saving || !!conflict}
              onClick={saveEdition}
            >
              {saving ? "Saving…" : shared ? "Save workspace version" : "Save private version"}
            </Button>
            <Button variant="secondary" onClick={() => present(0)}>
              Present
            </Button>
            <Button variant="outline" onClick={download}>
              Download text
            </Button>
          </div>
        </section>
      )}
    </>
  );
}
