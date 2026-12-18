import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { formatTimestamp } from "@/lib/format";
import { KIND_WORDS, wordOf, receiptOf, type Learned } from "@/lib/learned";
import { type Ask, useRead } from "./data";
import s from "./workspace.module.css";

export type Definition = {
  term: string;
  id: string;
  state: string;
  owner?: string;
  aliases: string[];
  area: string;
  statement: { text: string };
  approved_by?: string;
  approved_on?: string;
  links: { kind: string; label?: string; ref: string }[];
  versions: { id: string; author: string; text: string; recorded_at: string }[];
};

export type Proposal = { term: string; area: string; reason: string; example: string; body?: string };

export function Knowledge({
  conn,
  ask,
  review,
  initial,
}: {
  initial?: string;
  conn: string;
  ask?: Ask;
  review: (p: Proposal) => void;
}) {
  const [q, search] = useState("");
  const [kind, filter] = useState("all");
  const [active, select] = useState(initial || "");
  const id = encodeURIComponent(conn);
  const defs = useRead<Definition[]>("/record/definitions?connection_id=" + id);
  const learned = useRead<Learned>("/knowledge/" + id + "/learned?limit=200");
  const needle = q.toLowerCase().trim();
  const pages = (defs.data || []).map((page) => ({
    key: page.id,
    title: page.term,
    caption: page.state,
    area: page.area,
    page,
    item: undefined,
    index: [page.term, ...page.aliases, page.statement.text, page.owner, page.area].join(" "),
  }));
  const headline = (text: string) => text.split(" · ")[0].slice(0, 120);
  const snippets = (learned.data?.items || []).map((item, i) => ({
    key: "snippet-" + i,
    title: headline(item.text),
    caption: KIND_WORDS[item.kind],
    area: item.area,
    item,
    page: undefined,
    index: [item.text, item.author, item.area, item.kind, item.source, ...item.tables].join(" "),
  }));
  const rows = [...pages, ...snippets].filter(
    (r) =>
      r.index.toLowerCase().includes(needle) &&
      (kind === "all" ||
        (kind === "pages" ? r.page : kind === "published" ? r.page?.state === "published" : r.item)),
  );
  const chosen = rows.find((r) => r.key === active) || (active === initial ? undefined : rows[0]);
  const item = chosen?.item,
    page = chosen?.page;
  const related = item
    ? snippets
        .filter((s) => s.item !== item && s.item.tables.some((t) => item.tables.includes(t)))
        .slice(0, 6)
    : [];
  return (
    <div className={s.split}>
      <aside className={s.list}>
        <Input
          aria-label="Search knowledge"
          placeholder="Find a term, person or table"
          value={q}
          onChange={(e) => {
            select("");
            search(e.target.value);
          }}
        />
        <SelectField
          aria-label="Knowledge type"
          value={kind}
          onChange={(e) => {
            select("");
            filter(e.target.value);
          }}
        >
          <option value="all">All knowledge</option>
          <option value="pages">Definitions</option>
          <option value="published">Published</option>
          <option value="learned">Learned</option>
        </SelectField>
        <small>
          {rows.length} {rows.length === 1 ? "result" : "results"}{" "}
          {learned.data && learned.data.matched > snippets.length ? "· first 200 learned items" : ""}
        </small>
        {defs.error && <small>{defs.error}</small>}
        {learned.error && <small>{learned.error}</small>}
        {rows.map((r) => (
          <Button key={r.key} variant="ghost" aria-pressed={chosen === r} onClick={() => select(r.key)}>
            <span className={s.clamp}>{r.title}</span>
            <small>
              {r.caption} {r.area && " · " + r.area}
            </small>
          </Button>
        ))}
      </aside>
      <article className={s.detail}>
        {!chosen ? (
          <p>
            {defs.data && learned.data
              ? "No matching knowledge."
              : defs.error || learned.error || "Reading knowledge…"}
          </p>
        ) : (
          <>
            <small>
              {page ? "Definition · " + page.state : "Learned · " + item?.kind}{" "}
              {chosen.area && " · " + chosen.area}
            </small>
            <h1>{chosen.title}</h1>
            {page ? (
              <p style={{ whiteSpace: "pre-wrap" }}>{page.statement.text}</p>
            ) : (
              item &&
              item.text !== chosen.title && (
                <p style={{ whiteSpace: "pre-wrap" }}>
                  {item.text.slice(chosen.title.length).replace(/^ · /, "")}
                </p>
              )
            )}
            <div className={s.tools}>
              <Button
                onClick={() =>
                  review({
                    term: page?.term || wordOf(chosen.title),
                    area: chosen.area || "",
                    example: "",
                    reason: page
                      ? "Review " + page.term
                      : [
                          item?.source,
                          (item && receiptOf(item)) || item?.ref,
                          item?.author,
                          item?.as_of,
                          item?.tables.join(", "),
                        ]
                          .filter(Boolean)
                          .join(" · "),
                    body: page?.statement.text || item?.text,
                  })
                }
              >
                {page ? "Propose edit" : "Draft definition"}
              </Button>
              {ask && (
                <Button
                  variant="outline"
                  onClick={() =>
                    ask(
                      "What evidence supports “" +
                        chosen.title.slice(0, 220) +
                        "”? Cite the source and check for exceptions.",
                      conn,
                    )
                  }
                >
                  Ask Coworker
                </Button>
              )}
            </div>
            <div className={s.pair}>
              <section className={s.box}>
                <h2>Source</h2>
                {item ? (
                  <>
                    {KIND_WORDS[item.kind]}
                    <small>
                      {item.author || "Author unavailable"} · {item.as_of}
                    </small>
                    {item.tables.map((t) => (
                      <div key={t}>{t}</div>
                    ))}
                    {item.ref && <small>Reference {item.ref}</small>}
                  </>
                ) : (
                  <>
                    {page?.owner || "Unassigned"}
                    <small>
                      {page?.approved_by} {page?.approved_on}
                    </small>
                    {page?.aliases.length ? <p>Also called {page.aliases.join(", ")}</p> : null}
                  </>
                )}
              </section>
              <section className={s.box}>
                <h2>{item ? "Why it appears" : "Revision history"}</h2>
                {item ? (
                  <>
                    <p>{item.why || item.standing_said}</p>
                    <small>
                      {item.times} observations {item.uses !== null && " · " + item.uses + " uses"}
                    </small>
                  </>
                ) : (
                  page?.versions.map((v) => (
                    <details key={v.id}>
                      <summary>
                        {v.author} · {formatTimestamp(v.recorded_at)}
                      </summary>
                      {v.text}
                    </details>
                  ))
                )}
              </section>
            </div>
            {!!item?.lineage.length && (
              <details>
                <summary>Lineage</summary>
                {item.lineage.map((t, i) => (
                  <p key={i}>{t}</p>
                ))}
              </details>
            )}
            {!!page?.links.length && (
              <details>
                <summary>Related assets</summary>
                {page.links.map((link) => (
                  <p key={link.kind + link.ref}>
                    {link.label || link.ref} · {link.kind}
                  </p>
                ))}
              </details>
            )}
            {!!related.length && (
              <>
                <h2>Uses the same tables</h2>
                {related.map((r) => (
                  <Button
                    key={r.key}
                    variant="ghost"
                    style={{ display: "block", textAlign: "left", maxWidth: "100%" }}
                    onClick={() => {
                      search("");
                      filter("all");
                      select(r.key);
                    }}
                    className={s.related}
                  >
                    <span className={s.clamp}>{r.title}</span>
                  </Button>
                ))}
              </>
            )}
          </>
        )}
      </article>
    </div>
  );
}
