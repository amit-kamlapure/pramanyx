"use client";
import { useRouteConnection } from "@/components/shell/routeConnection";

import { use, useEffect, useState } from "react";
import { installWorkspaceHeader, setActiveWorkspace, workspaceHolding } from "@/lib/workspace";
import {
  getWorkspaces,
  type Workspace,
  getConnections,
  getOntology,
  type Connection,
  type OntologyGraph,
} from "@/lib/api";
import { listOntologySchemas } from "@/lib/objectTypes";
import { installAuthFetch } from "@/lib/auth";
import { getApiBase } from "@/lib/config";
import { shellOrigin } from "@/components/discover/host";
import { AreaMap } from "@/components/ontology/AreaMap";
import { PathImpact } from "@/components/ontology/PathImpact";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Find, type Destination } from "./find";
import { Assurance } from "./assurance";
import { Answers, Measures, DraftAnswer } from "./answers";
import { Knowledge, type Proposal } from "./knowledge";
import { Review } from "./review";
import { type Receipt, type Ask } from "./data";
import s from "./workspace.module.css";

if (typeof window !== "undefined") {
  installAuthFetch(getApiBase());
  installWorkspaceHeader();
}

function Impact({ conn, answer }: { conn: Connection; answer?: Receipt }) {
  const [schemas, setSchemas] = useState<string[]>([]);
  const [schema, select] = useState(answer?.schema || conn.schema_name || "");
  const [graph, setGraph] = useState<OntologyGraph>();
  const [error, fail] = useState("");
  useEffect(() => {
    let live = true;
    listOntologySchemas(conn.id)
      .then((xs) => {
        if (live) setSchemas(xs);
      })
      .catch(() => {
        if (live) fail("Schema list unavailable");
      });
    return () => {
      live = false;
    };
  }, [conn.id]);
  useEffect(() => {
    let live = true;
    getOntology(conn.id, schema || undefined)
      .then((g) => {
        if (live) setGraph(g);
      })
      .catch((e) => {
        if (live) {
          fail(e.message);
          if (e.builtSchemas?.length)
            setSchemas((xs) => Array.from(new Set<string>([...xs, ...e.builtSchemas])));
        }
      });
    return () => {
      live = false;
    };
  }, [conn.id, schema]);
  return (
    <div className={s.detail} style={{ flex: 1 }}>
      <div className={s.tools}>
        <strong>Source schema</strong>
        <SelectField
          aria-label="Schema"
          value={schema}
          onChange={(e) => {
            setGraph(undefined);
            fail("");
            select(e.target.value);
          }}
        >
          <option value="">Default schema</option>
          {Array.from(new Set([...schemas, schema]))
            .filter(Boolean)
            .map((x) => (
              <option key={x}>{x}</option>
            ))}
        </SelectField>
      </div>
      {error && <p role="alert">{error}</p>}
      {answer && <p className={s.quiet}>Current data · {answer.cut?.filters || answer.cut?.start || answer.cut?.end
        ? "Only definition filters apply. The extra filters on this answer are excluded."
        : "Uses the selected measure’s filters."}</p>}
      {graph ? (
        <PathImpact
          schemas={schemas}
          key={schema}
          initialTables={schema === (answer?.schema || conn.schema_name || "") ? answer?.tables : undefined}
          initialMetric={schema === answer?.schema && answer?.plan_verified ? answer.definition_digest : undefined}
          graph={graph}
          connection={conn.id}
          schema={schema || undefined}
        />
      ) : (
        !error && "Reading relationships…"
      )}
    </div>
  );
}

const tabs = ["Areas", "Answers", "Metrics", "Knowledge", "Review", "Impact", "Assurance"] as const;
type Tab = (typeof tabs)[number];

export default function Intelligence({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const q = use(searchParams);
  const [spaces, setSpaces] = useState<Workspace[]>([]);
  const [active, select] = useState("");
  const [problem, fail] = useState("");
  useEffect(() => {
    let live = true;
    getWorkspaces()
      .then((ws) => {
        if (!live) return;
        if (!ws.length) {
          fail("No accessible workspace.");
          return;
        }
        const saved = localStorage.getItem("pramanyx_last_workspace");
        const fallback = ws.find((w) => w.id === saved)?.id || ws[0].id;
        const id = (q.conn && workspaceHolding(ws, q.conn, fallback)) || fallback;
        setActiveWorkspace(id);
        select(id);
        setSpaces(ws);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
      setActiveWorkspace(null);
    };
  }, [q.conn]);
  const workspace = spaces.find((w) => w.id === active);
  if (!workspace)
    return (
      <main className={s.workspace}>
        <p role="status" className={s.detail}>
          {problem || "Opening your workspace…"}
        </p>
      </main>
    );
  return (
    <Centre
      key={active}
      workspace={workspace}
      q={q}
      picker={
        window.parent !== window && spaces.length > 1 ? (
          <SelectField
            aria-label="Workspace"
            value={active}
            onChange={(e) => {
              setActiveWorkspace(e.target.value);
              select(e.target.value);
            }}
          >
            {spaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
          </SelectField>
        ) : null
      }
    />
  );
}

function Centre({
  workspace,
  q,
  picker,
}: {
  workspace: Workspace;
  q: Record<string, string>;
  picker: React.ReactNode;
}) {
  const shell = shellOrigin(q.shell);
  const [all, setAll] = useState<Connection[]>([]);
  const [id, setId] = useState(q.conn || "");
  useRouteConnection(id);
  const [baseline, setBaseline] = useState("");
  const card = q.receipt;
  const [impact, setImpact] = useState<Receipt>();
  const [receipt, inspect] = useState(q.receipt || "");
  const [tab, setTab] = useState<Tab>(receipt ? "Answers" : "Areas");
  const [seen, setSeen] = useState<Set<Tab>>(() => new Set([tab]));
  const [error, fail] = useState("");
  const [refresh, update] = useState(0);
  const [finding, find] = useState(false);
  const [revision, revisit] = useState(0);
  const [target, route] = useState<Destination>();
  const [draft, setDraft] = useState<Proposal>();
  function show(t: Tab) {
    setSeen((prev) => new Set([...prev, t]));
    setTab(t);
  }
  function switchTo(next: string, t: Tab, ref = "") {
    find(false);
    route(undefined);
    setId(next);
    setBaseline("");
    inspect(ref);
    setDraft(undefined);
    setSeen(new Set([t]));
    setTab(t);
  }
  useEffect(() => {
    let live = true;
    getConnections()
      .then((connections) => {
        if (!live) return;
        const xs = connections.filter((c) =>
          (workspace.accessible_connection_ids ?? workspace.connection_ids).includes(c.id),
        );
        setAll(xs);
        if (!xs.length) fail("No connections available.");
        else if (!xs.some((c) => c.id === q.conn) && !q.receipt && !shell) setId(xs[0].id);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [q.conn, q.receipt, workspace, shell]);
  const ask: Ask | undefined = shell && card === receipt
    ? (text, connection) => {
        if (connection === q.conn)
          window.parent.postMessage({ type: "pramanyx:follow-up", receipt: card, text: text.slice(0, 400), connection }, shell);
      }
    : undefined;
  const conn = all.find((c) => c.id === id);
  if (shell && q.composer === "1" && q.conn)
    return conn ? <DraftAnswer conn={id} shell={shell} /> :
      <p role="status">{error || (all.length ? "This source is unavailable." : "Checking access…")}</p>;
  if (shell && (!q.conn || !card))
    return <main className={s.workspace}><p className={s.detail}>Open a source from a conversation to see its evidence.</p></main>;
  return (
    <main className={s.workspace}>
      {shell ? (
        (tab !== "Answers" || receipt !== card) && (
          <header className={s.bar}>
            <Button variant="ghost" size="sm" onClick={() => switchTo(q.conn, "Answers", card)}>Back to answer</Button>
            <span>{tab === "Areas" ? "Business areas" : tab === "Impact" ? "Relationship impact" : tab === "Assurance" ? "Protected answer" : tab === "Review" ? "Review wording" : "Related answer"}</span>
          </header>
        )
      ) : <header className={s.bar}>
        <strong>Intelligence</strong>
        {picker}
        <nav aria-label="Intelligence">
          {tabs.map((t) => (
            <Button key={t} size="sm" variant="ghost" aria-pressed={tab === t} onClick={() => show(t)}>
              {t}
            </Button>
          ))}
        </nav>
        {conn && (
          <Button size="sm" variant="outline" onClick={() => find(true)}>
            Find an answer
          </Button>
        )}
        {tab === "Areas" ? (
          <small style={{ marginLeft: "auto" }}>{workspace.name}</small>
        ) : (
          <SelectField
            style={{ marginLeft: "auto" }}
            aria-label="Connection"
            value={conn?.id || ""}
            onChange={(e) => switchTo(e.target.value, tab)}
          >
            {!conn && <option value="">Choose a connection</option>}
            {all.map((c) => (
              <option value={c.id} key={c.id}>
                {c.name}
              </option>
            ))}
          </SelectField>
        )}
      </header>}
      {finding && conn && (
        <Find
          key={id}
          conn={id}
          name={conn.name}
          ask={ask}
          close={() => find(false)}
          open={(to) => {
            find(false);
            revisit((n) => n + 1);
            if (to.tab === "Answers") inspect(to.id);
            else route(to);
            show(to.tab);
          }}
        />
      )}
      {error && <p role="alert">{error}</p>}
      {seen.has("Areas") && (
        <div hidden={tab !== "Areas"} className={s.body}>
          <AreaMap inlineInspector connectionId={id} ask={shell ? undefined : ask} />
        </div>
      )}
      {!conn && tab !== "Areas" && (
        <p className={s.detail}>
          {all.length ? shell ? "You no longer have access to this answer’s source." : "Select an available connection." : "Looking up connections…"}
        </p>
      )}
      {conn &&
        tabs
          .filter((t) => t !== "Areas" && seen.has(t))
          .map((t) => (
            <div key={t + id} hidden={tab !== t} className={s.body}>
              {t === "Assurance" ? (
                tab === t && <Assurance focused={!!shell} initial={baseline} conn={id} inspect={(r) => {
                  revisit(n => n + 1);
                  inspect(r);
                  show("Answers");
                }} />
              ) : t === "Impact" ? (
                <Impact conn={conn} answer={impact} />
              ) : t === "Answers" ? (
                <Answers
                  context={shell ? { explore: () => show("Areas"), simulate: a => { setImpact(a); show("Impact"); } } : undefined}
                  assurance={ref => {setBaseline(ref); show("Assurance");}}
                  active={tab === t}
                  key={receipt + ":" + revision}
                  conn={id}
                  initial={receipt}
                  inspectChat={
                    shell && card && receipt === card
                      ? () =>
                          window.parent.postMessage(
                            { type: "pramanyx:inspect-chat", receipt, connection: id },
                            shell,
                          )
                      : undefined
                  }
                  ask={ask}
                  suggest={(question, term) => {
                    setDraft({ term, area: "", reason: question, example: question });
                    show("Review");
                  }}
                />
              ) : t === "Metrics" ? (
                <Measures
                  key={target?.tab === "Metrics" ? revision : ""}
                  initial={target?.tab === "Metrics" ? target.id : undefined}
                  question={target?.tab === "Metrics" ? target.question : undefined}
                  conn={id}
                  ask={ask}
                  inspect={(r) => {
                    inspect(r);
                    show("Answers");
                  }}
                />
              ) : t === "Knowledge" ? (
                <Knowledge
                  key={refresh + ":" + (target?.tab === "Knowledge" ? revision : "")}
                  initial={target?.tab === "Knowledge" ? target.id : undefined}
                  conn={id}
                  ask={ask}
                  review={(proposal) => {
                    setDraft(proposal);
                    show("Review");
                  }}
                />
              ) : (
                <Review
                  focused={!!shell}
                  changed={() => update((n) => n + 1)}
                  conn={id}
                  key={JSON.stringify(draft)}
                  initial={draft}
                  ask={ask}
                />
              )}
            </div>
          ))}
    </main>
  );
}
