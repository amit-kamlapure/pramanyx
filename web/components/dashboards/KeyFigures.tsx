import type { BriefingEdition } from "@/lib/api";
import { formatVariance } from "@/lib/format";
import { amount } from "@/components/brief/dailyFigures";
import styles from "./ReportModules.module.css";

export function readings(edition: BriefingEdition) {
  const {period} = edition;
  const watch = edition.remit?.checks ?? [];
  const priority = (id: string) => watch.includes(id) ? watch.indexOf(id) : watch.length + (edition.floor?.includes(id) ? 0 : 1);
  const targets = period.measured?.filter(f => f.held_to) ?? [];
  const figures = period.measured?.filter(f => f.current != null).sort((a,b) => priority(a.id) - priority(b.id)).slice(0, 5) ?? [];
  const comparable = (f: typeof figures[number]) => !period.compare_withheld &&
    f.status === "final" && f.equal_age?.equal !== false && f.previous != null && f.previous > 0 && f.rel != null;
  return { figures, targets, comparable };
}

export function KeyFigures({edition, only}: {edition: BriefingEdition; only?: 'metrics' | 'targets'}) {
  const {figures, targets, comparable} = readings(edition);
  return <>
      {only !== 'targets' && figures.length > 0 && <dl className={styles.ticker}>
        {figures.map(f => <div key={f.id} title={f.why}>
          <dt>{f.label}</dt><dd>{amount(f, "current")}</dd>
          <dd data-tone={!comparable(f) || !f.rel || f.better === "none" ? undefined
            : (f.rel > 0) === (f.better === "up") ? "gain" : "loss"}>{comparable(f) ? formatVariance(f.rel) : f.status === "final" ? "—" : "Preliminary"}</dd>
        </div>)}
      </dl>}
      {only !== 'metrics' && targets.length > 0 && <section aria-label="Performance against targets">
        {targets.map(f => <p key={f.id} className="aug-fs-sm">
          <strong>{f.label}</strong> · {f.current == null ? "Not measured" : amount(f, "current")} · Target {amount({...f,current:f.held_to!.value,current_text:null}, "current")}
          {" · "}{f.current == null ? "Not scored" : ({green:"On target",yellow:"Warning",red:"Off target"} as Record<string,string>)[f.held_to!.status] ?? "Not scored"}
          {f.owner && " · " + f.owner}
        </p>)}
      </section>}
  </>;
}
