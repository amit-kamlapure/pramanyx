import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { formatTimestamp } from "@/lib/format";
import { appliedScope } from "./data";
import type { Receipt } from "./data";
import s from "./workspace.module.css";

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
              <h2>Decision brief</h2>
              <small>
                Includes the recorded value, filters and source references. Notes stay here until you switch
                answers.
              </small>
              <label>
                Title
                <Input value={title} onChange={(e) => rename(e.target.value)} maxLength={300} />
              </label>
              <div className={s.pair}>
                <label>
                  Interpretation
                  <Textarea
                    aria-label="Interpretation"
                    value={note}
                    onChange={(e) => edit(e.target.value)}
                    maxLength={1800}
                  />
                </label>
                <label>
                  Next step
                  <Textarea
                    aria-label="Next step"
                    value={next}
                    onChange={(e) => decide(e.target.value)}
                    maxLength={900}
                  />
                </label>
              </div>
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
            <Button onClick={() => present(0)}>Present</Button>
            <Button variant="outline" onClick={download}>
              Download text
            </Button>
          </div>
        </section>
      )}
    </>
  );
}
