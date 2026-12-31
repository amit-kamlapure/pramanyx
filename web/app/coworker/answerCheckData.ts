import { answerOfTurn } from "@/lib/answerEnvelope";
import type { ChatTurn } from "@/lib/chatTurn";
import type { TraceSummary } from "@/lib/api";

export type Sample = { question: string; sql: string };
export type Result = {
  question: string; id: string; traceId: string; ms: number; text: string; sql: string[];
  grids: {columns:string[]; rows: unknown[][]}[]; cached: boolean; problem: string;
  reference?: unknown[][]; referenceError?: string; trace?: TraceSummary;
  recovered?: boolean;
  verdict?: "Correct" | "Partial" | "Wrong" | "Unanswered"; note?: string;
};

export function parseSamples(raw:string): Sample[] {
  const data = JSON.parse(raw);
  if (!Array.isArray(data) || !data.length || data.length > 100) throw Error("Provide 1–100 cases.");
  return data.map(({question,sql}, i) => {
    if (typeof question !== "string" || !question.trim() || typeof sql !== "string" ||
        !/^\s*(select|with)\b/i.test(sql) || sql.includes(";")) throw Error("Check question and single reference query at row "+(i+1));
    return {question: question.trim(), sql};
  });
}

export function resultOf(turn: ChatTurn, id: string, traceId: string, ms: number): Result {
  const a = answerOfTurn(turn);
  const story = [a.headline,a.body,...a.caveats,a.gaps,turn.deepReport?.executive_summary,turn.clarify?.question]
    .filter((x):x is string=>!!x);
  const grids = [...(a.grid ? [a.grid] : []), ...a.exhibits.map(x=>x.grid)];
  if (!grids.length && turn.columns.length) grids.push({columns:turn.columns,rows:turn.rows});
  return {id,traceId,ms,question:turn.question,text:[...new Set(story)].join("\n"),grids,
    sql:a.provenance.sql.length ? a.provenance.sql : turn.sql ? [turn.sql] : [],
    problem:turn.error || a.error || (turn.clarify ? "Clarification requested" : ""),cached:turn.fromCache};
}

export function usage(t?:TraceSummary) {
  return t && t.llm_calls>0 && t.ok!=null && !t.calls_without_usage && t.total_tokens!=null ? t.total_tokens : null;
}

export function stats(rows:Result[]) {
  const times=rows.map(r=>r.ms).sort((a,b)=>a-b);
  const n=times.length;
  const known=rows.flatMap(r=>usage(r.trace)??[]);
  const correct=rows.filter(r=>r.verdict==="Correct" && r.reference && !r.problem);
  return {correct:correct.length,fast:correct.filter(r=>r.ms<10000).length,
    reviewed:rows.filter(r=>r.verdict).length, under:times.filter(ms=>ms<10000).length,
    median:n?(times[Math.floor((n-1)/2)]+times[Math.floor(n/2)])/2:null,
    p95:n?times[Math.ceil(0.95*n)-1]:null, tokens:known.reduce((a,b)=>a+b,0),coverage:known.length};
}
