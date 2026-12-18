import { useEffect, useRef, useState } from "react";
import { parseQuestion } from "./questionMatch";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatTimestamp } from "@/lib/format";
import { appliedScope, type Ask, type Page, useRead } from "./data";
import type { Metric } from "./answers";
import type { Definition } from "./knowledge";
import s from "./workspace.module.css";

type Agent = { id: string; name: string; purpose: string };
export type Destination = { tab: "Answers" | "Metrics" | "Knowledge"; id: string; question: string };

const common = new Set(
  "a an the for of on how are were and is what was do does can i show me our in to my".split(" "),
);
function terms(input: string) {
  return new Set((input.toLowerCase().match(/[\p{L}\p{N}]+/gu) || []).filter((t) => !common.has(t)));
}

// Search only the selected connection. A match can open evidence or start a draft.
// The user's question is never interpreted as executable SQL or as a metric filter.
export function Find({
  conn,
  name,
  ask,
  close,
  open,
}: {
  conn: string;
  name: string;
  ask?: Ask;
  close: () => void;
  open: (target: Destination) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [input, edit] = useState("");
  const question = input.trim();
  const query = "?connection_id=" + encodeURIComponent(conn);
  const metrics = useRead<Metric[]>("/metrics" + query);
  const definitions = useRead<Definition[]>("/record/definitions" + query);
  const history = useRead<Page>("/answer-comparisons" + query);
  const agents = useRead<{ agents: Agent[] }>(ask ? "/agents/custom/routing" + query : "");
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    node.querySelector("input")?.focus();
    return () => node.close();
  }, []);
  const wanted = terms(question);
  const rows: { label: string; detail: string; id: string; score: number; choose: () => void }[] = [];
  function add(
    label: string,
    detail: string,
    id: string,
    synonyms: string,
    choose: () => void,
    priority: number,
  ) {
    const title = terms(label);
    const keywords = terms(synonyms);
    const matches = [...wanted].filter((t) => title.has(t) || keywords.has(t));
    if (question && !matches.length) return;
    const score = matches.reduce((n, word) => n + (title.has(word) ? 2 : 1), 0);
    rows.push({
      label,
      detail: detail + (matches.length ? " · " + matches.join(", ") : ""),
      id,
      score: score * 10 + priority,
      choose,
    });
  }
  for (const m of metrics.data || []) {
    if (m.status !== "approved" || !m.definition_digest) continue;
    add(
      m.label || m.name,
      "Approved metric · v" + m.version + (m.home_schema !== "*" ? " · " + m.home_schema : ""),
      "m-" + m.definition_digest,
      [m.name, m.description].join(" "),
      () => open({ tab: "Metrics", id: m.definition_digest, question }),
      parseQuestion(question, [m.label, m.name]) ? 10000 : 4,
    );
  }
  for (const d of definitions.data || []) {
    if (d.state !== "published") continue;
    add(
      d.term,
      "Published definition",
      "d-" + d.id,
      [...d.aliases, d.area].join(" "),
      () => open({ tab: "Knowledge", id: d.id, question }),
      3,
    );
  }
  if (ask)
    for (const a of agents.data?.agents || []) {
      const prompt = "Ask the " + a.name + " agent: " + question;
      if (prompt.length <= 400)
        add(
          a.name,
          "Draft with agent",
          "a-" + a.id,
          a.purpose,
          () => {
            close();
            ask(prompt, conn);
          },
          2,
        );
    }
  const seen = new Set<string>();
  for (const r of history.data?.items || []) {
    const identity = JSON.stringify([r.surface, r.metric, r.question, r.cut]);
    if (seen.has(identity) || r.connection !== conn) continue;
    seen.add(identity);
    add(
      r.question,
      [r.surface + " receipt", ...appliedScope(r), formatTimestamp(r.time, "short")].join(" · "),
      "r-" + r.id,
      [r.metric, ...appliedScope(r)].join(" "),
      () => open({ tab: "Answers", id: r.id, question }),
      1,
    );
  }
  rows.sort((a, b) => b.score - a.score);
  const best = rows[0];
  const recommended =
    question && best && best.score >= 10000 && (!rows[1] || rows[1].score < 10000) ? best : undefined;
  const sources = [metrics, definitions, history, ...(ask ? [agents] : [])];
  const loading = sources.some((source) => !source.data && !source.error);
  return (
    <dialog className={s.find} ref={dialog} aria-label="Find an answer" onCancel={close}>
      <div className={s.tools}>
        <strong>Find an answer</strong>
        <small>{name}</small>
        <Button size="sm" variant="ghost" onClick={close} style={{ marginLeft: "auto" }}>
          Close
        </Button>
      </div>
      <Input
        aria-label="Your question"
        value={input}
        maxLength={350}
        placeholder="Ask a question or find a metric"
        onChange={(e) => edit(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.nativeEvent.isComposing && !loading) recommended?.choose();
        }}
      />
      <small role="status">
        {loading
          ? "Searching…"
          : !rows.length
            ? "No matching terms."
            : "Matched words · " + rows.length + " results"}
        {sources.some((source) => source.error) && " · Some sources unavailable"}
      </small>
      {recommended && !loading && (
        <div className={s.tools}>
          <Button onClick={recommended.choose}>Review matched metric</Button>
          <small>{recommended.label} · Exact name · Enter</small>
        </div>
      )}
      <div className={s.list}>
        {rows.map((row) => (
          <Button key={row.id} variant="ghost" onClick={row.choose}>
            <span className={s.clamp}>{row.label}</span>
            <small>{row.detail}</small>
          </Button>
        ))}
      </div>
      {ask && question && (
        <Button
          onClick={() => {
            close();
            ask(question, conn);
          }}
        >
          Draft question in chat
        </Button>
      )}
    </dialog>
  );
}
