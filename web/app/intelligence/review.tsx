import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { Learned } from "@/lib/learned";
import type { SuggestedArea } from "@/lib/areas";
import { read, useRead, type Ask, type Page } from "./data";
import s from "./workspace.module.css";

type Target = { term: string; area: string };
type Definition = Target & { id: string; statement: { text: string }; state: string; owner: string };
type Row = {
  id: string;
  source: string;
  title: string;
  detail: string;
  count: number;
  area: string;
  actions?: { open?: { definition?: Target; new_definition?: Target } }[];
};
type Preview = {
  tested: number;
  more: boolean;
  rows: { question: string; before: number | null; after: number | null }[];
  links: unknown[];
};
import type { Proposal as Choice } from "./knowledge";

export function Review({
  focused,
  conn,
  initial,
  ask,
  changed,
}: {
  conn: string;
  initial?: Choice;
  focused?: boolean;
  changed: () => void;
  ask?: Ask;
}) {
  const id = encodeURIComponent(conn);
  const queue = useRead<{ items: Row[] }>(focused ? "" : "/knowledge/" + id + "/review?limit=500");
  const receipts = useRead<Page>(focused ? "" : "/answer-comparisons?connection_id=" + id);
  const areas = useRead<{ suggested: SuggestedArea[] }>(focused ? "" : "/areas/" + id + "/suggested");
  const [version, bump] = useState(0);
  const defs = useRead<Definition[]>("/record/definitions?connection_id=" + id + "&refresh=" + version);
  const [choice, choose] = useState<Choice>(initial || { term: "", area: "", example: "", reason: "" });
  const recurring = new Map<string, { text: string; n: number }>();
  for (const a of receipts.data?.items || []) {
    if (!a.question?.trim() || a.metric === a.question) continue;
    const key = a.question.toLowerCase().trim().replace(/\s+/g, " ");
    recurring.set(key, { text: a.question, n: (recurring.get(key)?.n || 0) + 1 });
  }
  const rows = (queue.data?.items || []).filter(
    (r) =>
      ["definition_edit", "new_definition"].includes(r.source) ||
      (["unanswered", "framing_miss"].includes(r.source) &&
        r.count >= 2 &&
        !/:(unkept|own-runs)$/.test(r.id)),
  );
  return (
    <div className={focused ? s.focused : s.split}>
      {!focused && <aside className={s.list}>
        <h2>Knowledge review</h2>
        <Button variant="outline" onClick={() => choose({ term: "", area: "", example: "", reason: "" })}>
          New definition
        </Button>
        {queue.error && <small>{queue.error}</small>}
        {rows.map((r) => {
          const target = r.actions?.map((a) => a.open?.definition || a.open?.new_definition).find(Boolean);
          return (
            <Button
              key={r.id}
              variant="ghost"
              onClick={() =>
                choose({
                  term: target?.term || "",
                  area: target?.area || r.area || "",
                  example: target?.term ? "" : r.title,
                  reason: r.detail || r.title,
                  body: r.source === "new_definition" ? r.detail : undefined,
                })
              }
            >
              {r.title}
              <small>{r.detail}</small>
            </Button>
          );
        })}
        {receipts.error && <small>{receipts.error}</small>}
        {[...recurring.values()]
          .filter((a) => a.n > 1)
          .map((a) => (
            <Button
              key={a.text}
              variant="ghost"
              onClick={() => choose({ term: "", area: "", example: a.text, reason: a.text })}
            >
              {a.text}
              <small>{a.n} recent answers</small>
            </Button>
          ))}
        <h2>Definitions</h2>
        {defs.data?.map((d) => (
          <Button
            variant="ghost"
            key={d.id}
            onClick={() => choose({ term: d.term, area: d.area, example: "", reason: "" })}
          >
            {d.term}
            <small>
              {d.state} {d.area}
            </small>
          </Button>
        ))}
        {defs.error && <p role="alert">{defs.error}</p>}
        {areas.error && <small>{areas.error}</small>}
        {!!areas.data?.suggested.length && <h2>Inferred areas</h2>}
        {areas.data?.suggested.map((a) => (
          <details key={a.id}>
            <summary>{a.label}</summary>
            <small>{a.tables.join(", ")}</small>
          </details>
        ))}
      </aside>}
      {!defs.data && <p role="status" className={s.detail}>{defs.error || "Reading definitions…"}</p>}
      {defs.data && (
        <Editor
          key={version + JSON.stringify(choice)}
          {...{ choice, conn, ask }}
          defs={defs.data}
          refresh={(term, area) => {
            changed();
            bump((x) => x + 1);
            choose({ term, area, example: "", reason: "" });
          }}
        />
      )}
    </div>
  );
}

function Editor({
  choice,
  conn,
  defs,
  ask,
  refresh,
}: {
  choice: Choice;
  conn: string;
  defs: Definition[];
  ask?: Ask;
  refresh: (term: string, area: string) => void;
}) {
  const [term, setTerm] = useState(choice.term.slice(0, 120));
  const [area, setArea] = useState(choice.area);
  const [example, setExample] = useState(choice.example.slice(0, 500));
  const normalize = (value: string) =>
    value
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 80);
  const current = defs.find(
    (d) => normalize(d.term) === normalize(term) && normalize(d.area) === normalize(area),
  );
  const [text, edit] = useState((choice.body || current?.statement.text || "").slice(0, 4000));
  const learned = useRead<Learned>(
    choice.term
      ? "/knowledge/" + encodeURIComponent(conn) + "/learned?limit=5&about=" + encodeURIComponent(choice.term)
      : "",
  );
  const [preview, set] = useState<{ key: string; result: Preview }>();
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  const [saved, done] = useState(false);
  const payload = {
    connection_id: conn,
    term: term.trim(),
    area: area.trim(),
    text: text.trim(),
    previous: current?.id || "",
    question: example.trim(),
  };
  const key = JSON.stringify(payload);
  const result = preview?.key === key ? preview.result : null;
  async function submit(save: boolean) {
    wait(true);
    fail("");
    try {
      if (save && result) {
        await read("/record/definitions/draft", undefined, {
          ...payload,
          why: (choice.reason || example).slice(0, 400),
        });
        done(true);
      } else set({ key, result: await read<Preview>("/record/definitions/preview", undefined, payload) });
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  return (
    <section className={s.detail}>
      <h1>{current ? "Suggest an edit" : "Draft a definition"}</h1>
      {choice.reason && !choice.reason.startsWith("Review ") && <p className={s.quiet}>{choice.reason}</p>}
      <fieldset disabled={busy || saved}>
        <div className={s.pair}>
          <label>
            Term
            <Input value={term} maxLength={120} onChange={(e) => setTerm(e.target.value)} />
          </label>
          <label>
            Area ID (optional)
            <Input value={area} maxLength={120} onChange={(e) => setArea(e.target.value)} />
          </label>
        </div>
        <div className={s.pair}>
          <div className={s.box}>
            <h2>Current</h2>
            {current?.statement.text || "No local definition"}
            {current && (
              <small>
                {current.owner} · {current.state}
              </small>
            )}
          </div>
          <label>
            Proposed
            <Textarea
              aria-label="Proposed"
              rows={4}
              value={text}
              maxLength={4000}
              onChange={(e) => edit(e.target.value)}
            />
          </label>
        </div>
        {learned.error && <small>{learned.error}</small>}
        {learned.data && learned.data.items.length > 0 && (
          <details style={{ marginBottom: 12 }}>
            <summary>Supporting evidence · {learned.data.items.length} sources</summary>
            {learned.data.items.map((l, i) => (
              <div key={i} className={s.box}>
                <small>
                  {l.source} · {l.as_of} · {l.tables.join(", ")} · {l.ref}
                </small>
                <p>{l.text}</p>
                <Button variant="outline" onClick={() => edit((text + "\n" + l.text).trim().slice(0, 4000))}>
                  Append evidence
                </Button>
              </div>
            ))}
          </details>
        )}
        <label>
          Example question
          <Input value={example} maxLength={500} onChange={(e) => setExample(e.target.value)} />
        </label>
        <div className={s.tools} style={{ marginTop: 16 }}>
          <Button variant="outline" disabled={!payload.term || !payload.text} onClick={() => submit(false)}>
            Simulate impact
          </Button>
          <Button disabled={!result || text.trim() === current?.statement.text} onClick={() => submit(true)}>
            {current ? "Submit suggestion" : "Save draft"}
          </Button>
          {ask && example && (
            <Button variant="ghost" onClick={() => ask(example, conn)}>
              Ask Coworker
            </Button>
          )}
        </div>
      </fieldset>
      {saved && (
        <p role="status">
          Sent for review. Nothing published.{" "}
          <Button variant="ghost" onClick={() => refresh(payload.term, payload.area)}>
            View definition
          </Button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {result && (
        <div aria-live="polite">
          <h2>
            Retrieval rank · {result.tested} questions checked{result.more ? " (recent sample)" : ""} ·{" "}
            {result.links.length} linked assets
          </h2>
          <small>Title and keyword matches only. No SQL or embeddings run.</small>
          {!result.rows.length && <p>No matching questions or rank changes.</p>}
          {result.rows.map((r) => (
            <p key={r.question}>
              <strong>
                {r.before ?? "Absent"} → {r.after ?? "Absent"}
              </strong>{" "}
              · {r.question}
            </p>
          ))}
        </div>
      )}
    </section>
  );
}
