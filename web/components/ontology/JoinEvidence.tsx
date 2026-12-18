import type { OntologyEntity, OntologyGraph, OntologyRelationship } from "@/lib/api";
import { formatCount, pct } from "@/lib/format";
import { SelectField } from "@/components/ui/select";
import type { Link } from "./JoinSuggestions";

// Optional evidence in the served graph. Older graphs can lack either measurement.
type Entity = OntologyEntity & { backing?: { key_columns?: string[]; verified?: boolean | null } };
type Relationship = OntologyRelationship & { measured_cardinality?: string | null };
export type KeyEvidence = { unavailable: string } | {
  cardinality: string | null;
  rows: string;
  targets: string;
  leftDistinct: string;
  rightDistinct: string;
  nulls: string;
  target_nulls: string;
  matched: string;
  orphans: string;
  extra: string;
};

const warning = { color: "var(--amb4)" };
const quiet = { color: "var(--t2)" };

function grain(entity?: Entity) {
  const keys = entity?.backing?.key_columns;
  const name = keys?.length ? keys.join(" + ") : entity?.identity_key;
  if (!name) return "Unknown grain";
  const verified = entity?.backing?.verified;
  if (verified === false) return name + " · identity check failed";
  return name + (verified ? " · measured grain" : " · candidate grain");
}

function identity(entity: Entity, key: string) {
  return entity.identity_key === key && (entity.backing?.verified ?? entity.grain_verified)
    && (entity.backing?.key_columns?.length ?? 0) <= 1;
}

export function assess(graph: OntologyGraph, from: string, step: Link) {
  const rel: Relationship | undefined = graph.relationships[step.relationship];
  if (!rel) return { reason: "Custom keys", summary: "Proposed equality", shape: "", measured: false };
  const forward = from === rel.from_entity;
  const measured = !!rel.measured_cardinality;
  const raw = rel.measured_cardinality || rel.cardinality;
  const shape = forward ? raw : raw.split(":").reverse().join(":");
  const a = graph.entities[from], b = graph.entities[step.target];
  const left = a.properties[step.left], right = b.properties[step.right];
  const anchored = identity(a, step.left) || identity(b, step.right);
  const temporal = [left, right].some(p => p?.semantic_type === "timestamp" || /^(date|time)/i.test(p?.data_type));
  const generic = /^(id|key|uuid)$/i;
  const declared = rel.join_confidence === "declared";
  const overlap = rel.value_overlap;
  const reason = !left || !right ? "Missing property"
    : overlap === 0 ? "No key overlap"
    : measured && shape === "N:N" ? "Both keys repeat"
    : !declared && temporal ? "Time equality"
    : !declared && generic.test(step.left) && generic.test(step.right) ? "Unrelated identifiers may overlap"
    : !declared && !anchored ? "No verified identity on either key"
    : "";
  const basis = declared ? "Declared" : rel.join_confidence === "verified" ? "Value checked" : "Inferred";
  const summary = [basis, (measured ? "measured " : "estimated ") + shape,
    overlap == null || overlap < 0 ? "overlap unknown" : pct(overlap, 1) + " key overlap"].join(" · ");
  return { reason, summary, shape, measured };
}

// A catalog can expose only one FK per table pair. Surface other named roles
// (billing_address_id, shippingAddressId) for simulation, never as graph facts.
function alternativesFor(graph: OntologyGraph, from: string, link: Link, edges: Map<string, Link[]>) {
  const choices = (edges.get(from) || []).filter(x => x.target === link.target);
  const token = (s: string) => s.replace(/([a-z0-9])([A-Z])/g, "$1_$2").toLowerCase();
  function roles(parent: string, child: string, reverse: boolean) {
    const entity = graph.entities[parent];
    if (!entity || !graph.entities[child] || !identity(entity, entity.identity_key)) return;
    const key = entity.identity_key;
    const root = token(parent);
    const suffix = token(key).replace(/^_/, "");
    if (!key || !/^(id|key|uuid)$/.test(suffix) && !suffix.startsWith(root + "_")) return;
    const expected = suffix.startsWith(root + "_") ? suffix : root + "_" + suffix;
    for (const column of Object.keys(graph.entities[child].properties)) {
      const name = token(column);
      if (name !== expected && !name.endsWith("_" + expected)) continue;
      const left = reverse ? key : column, right = reverse ? column : key;
      if (!choices.some(x => x.left === left && x.right === right))
        choices.push({ target: link.target, left, right, relationship: "" });
    }
  }
  roles(link.target, from, false);
  roles(from, link.target, true);
  return choices;
}

function count(n: string) {
  return Number.isSafeInteger(Number(n)) ? formatCount(Number(n)) : n;
}

function Counts({ check, shape }: { check: KeyEvidence; shape: string }) {
  if ("unavailable" in check) return <p>{check.unavailable}</p>;
  return (
    <div className="grid gap-1">
      <strong>
        {check.cardinality ? "Measured " + check.cardinality : "Cardinality unknown"}
        {check.cardinality && shape && shape !== check.cardinality && <span style={warning}> · Graph says {shape}</span>}
        {" · "}{count(check.matched)} of {count(check.rows)} source rows match
        {check.rows !== "0" && " (" + pct(Number(check.matched) / Number(check.rows), 1) + ")"}
      </strong>
      <div>Distinct non-null keys · {count(check.leftDistinct)} of {count(check.rows)} rows → {count(check.rightDistinct)} of {count(check.targets)} rows</div>
      <div>Null keys · {count(check.nulls)} → {count(check.target_nulls)} · Unmatched non-null rows · {count(check.orphans)} · Extra rows · {count(check.extra)}</div>
      {check.matched !== check.rows && check.matched !== "0" &&
        <p style={warning}>An inner join drops rows with null or unmatched keys. Check whether they belong in the total.</p>}
      {check.matched === "0" ? <p style={warning}>No matches. Check the key domains.</p>
        : check.cardinality === "N:N" ? <p style={warning}>Both keys repeat. Check for a missing key component or a bridge table.</p>
        : check.extra !== "0" ? <p style={warning}>Fanout can inflate totals. Aggregate the target by key or count each matching source row once.</p>
        : null}
    </div>
  );
}

export function JoinEvidence({ graph, path, links, edges, evidence, change, busy }: {
  graph: OntologyGraph;
  path: string[];
  links: Link[];
  edges: Map<string, Link[]>;
  evidence?: KeyEvidence[];
  change: (links: Link[]) => void;
  busy: boolean;
}) {
  return (
    <section aria-label="Review join keys" className="grid gap-3" style={{ overflowWrap: "anywhere" }}>
      <div>
        <strong>Review join keys</strong>
        <p style={quiet}>{evidence?.length ? "Live counts cover each pair independently, before path and measure filters." :
          "Graph evidence only. Simulate impact for live key counts."} Key overlap can reach 100% even when rows drop. Changes affect this simulation only.</p>
      </div>
      {links.map((link, i) => {
        const from = path[i];
        const alternatives = alternativesFor(graph, from, link, edges);
        const selected = alternatives.findIndex(x => x.left === link.left && x.right === link.right &&
          x.relationship === link.relationship);
        const { reason, summary, shape } = assess(graph, from, link);
        const check = evidence?.[i];
        return (
          <div key={JSON.stringify([from, link])} className="grid gap-1 pt-2" style={{ borderTop: "1px solid var(--b1)" }}>
            <strong>{i + 1} · {from}.{link.left} → {link.target}.{link.right}</strong>
            <div style={quiet}>{grain(graph.entities[from])} → {grain(graph.entities[link.target])}</div>
            <div style={quiet}>{summary}{reason && <span style={warning}> · {reason}</span>}</div>
            {i > 0 && links[i-1].right === link.left && (
              <p style={warning}>This path can include other records sharing {from}.{link.left}.</p>
            )}
            {alternatives.length + Number(selected < 0) > 1 && (
              <label className="flex items-center gap-2 flex-wrap">
                <span style={warning}>{alternatives.length + Number(selected < 0)} key pairs · Check which event or role you mean</span>
                <SelectField aria-label={"Review keys for step " + (i + 1)} disabled={busy}
                  value={String(selected)} onChange={e => {
                    const picked = alternatives[Number(e.target.value)];
                    if (picked) change(links.map((x, j) => j === i ? picked : x));
                  }}>
                  {selected < 0 && <option value="-1">Custom keys</option>}
                  {alternatives.map((x, index) => (
                    <option key={JSON.stringify(x)} value={String(index)}>{x.left + " = " + x.right + (x.relationship ? "" : " · unverified")}</option>
                  ))}
                </SelectField>
              </label>
            )}
            {check && <Counts check={check} shape={shape} />}
          </div>
        );
      })}
    </section>
  );
}
