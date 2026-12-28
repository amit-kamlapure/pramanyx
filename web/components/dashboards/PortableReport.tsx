"use client";

import { lazy, Suspense, useEffect, useState } from "react";
import { send, type Item } from "@/components/intake/portableApi";
import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { portableReport, type PortableReportConfig as Config } from "@/lib/dashboards/catalog";
import { usePieces } from "./OntologyPieces";

const PortableMetric = lazy(() => import("@/components/intake/PortableMetric").then(m => ({ default: m.PortableMetric })));
type Migrated = Item & { dashboard: NonNullable<Item["dashboard"]> };

// Mounted afresh per reader, workspace and connection. Never persist inventory or results.
function useInventory(connection: string) {
  const [items, setItems] = useState<Migrated[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    send<{ items: Item[] }>("/intake/portable/" + encodeURIComponent(connection))
      .then(data => {
        if (live) setItems(data.items.filter((item): item is Migrated =>
          item.readable === true && !!item.dashboard && Object.hasOwn(item.labels, item.dashboard.metric)));
      })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [connection]);
  return { items, status: failed ? "Unable to verify portable reports under your current access."
    : !items ? "Checking portable reports…" : !items.length ? "No readable migrated reports here." : "" };
}

function matches(item: Migrated, report: Config) {
  return item.id === report.id && item.revision === report.revision && item.dashboard.metric === report.metric;
}

export function PortableReport({ report }: { report: Config }) {
  const { asGroup, connectionId } = usePieces();
  if (asGroup || connectionId !== report.connection) return <p>Portable metric withheld in this view.</p>;
  return <Reading report={report} />;
}

function Reading({ report }: { report: Config }) {
  const { items, status } = useInventory(report.connection);
  const item = items?.find(i => matches(i, report));
  if (!item) return <p>{status || "This metric or revision is unavailable. Check access or edit the report."}</p>;
  return <div data-private-metric="" className="min-w-0 overflow-auto">
    <Suspense fallback="Loading metric…">
      <PortableMetric conn={report.connection} item={item} metric={report.metric} defaults={report.defaults} />
    </Suspense>
  </div>;
}

type PickerProps = {
  connection: string; workspace: string; current?: Config;
  save: (report: Config, title: string) => void;
};

export function PortablePicker(props: PickerProps) {
  const [open, toggle] = useState(false);
  return <>
    <Button size="sm" variant="secondary" onClick={() => toggle(true)}>
      {props.current ? "Edit portable metric" : "Choose portable metric"}
    </Button>
    <FormDialog title="Portable metric" open={open} onOpenChange={toggle}
      description="Choose a migrated report and its starting dates. This metric runs only in your own app.">
      {open && <Choices {...props} save={(report, title) => { props.save(report, title); toggle(false); }} />}
    </FormDialog>
  </>;
}

function Choices({ connection, workspace, current, save }: PickerProps) {
  const { items, status } = useInventory(connection);
  const [choice, choose] = useState(current);
  const selected = choice && items?.find(i => matches(i, choice));
  const valid = selected && choice && portableReport.safeParse(choice).success
    && choice.defaults.start >= selected.start && choice.defaults.end <= selected.end;
  if (status) return <p role="status">{status}</p>;
  return <div className="grid min-w-0 gap-3">
    {items?.map(item => {
      const { title, metric, start, end, as_of } = item.dashboard;
      return <Button key={item.id} size="sm" variant="secondary" aria-pressed={selected === item}
        className="h-auto whitespace-normal break-words py-2"
        onClick={() => choose({ kind: "portable", connection, workspace, id: item.id,
          revision: item.revision, metric, defaults: { start, end, as_of } })}>
        {title} · {item.labels[metric]} · {item.id} · revision {item.revision}
      </Button>;
    })}
    {choice && !selected && <p>The saved metric or revision is unavailable. Choose a report to replace it.</p>}
    {choice && selected && <>
      {(["start", "end", "as_of"] as const).map((key, i) => <label key={key}>
        {["From", "Through", "As of"][i]}
        <Input type="date" value={choice.defaults[key]} min={selected.start} max={key === "as_of" ? undefined : selected.end}
          onChange={e => choose({ ...choice, defaults: { ...choice.defaults, [key]: e.target.value } })} />
      </label>)}
      {!valid && <p role="alert">Choose dates within coverage, ending on or before the cutoff.</p>}
      <Button size="sm" disabled={!valid} onClick={() => save(choice, selected.dashboard.title)}>Apply to app</Button>
    </>}
  </div>;
}
