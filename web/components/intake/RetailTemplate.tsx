import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { formatDateAs } from "@/lib/format";
import example from "@/lib/portableExample.json";

const fields = example.sources.orders.fields;
const roles = {
  steward: "Report owner",
  unrestricted: "All permitted regions",
  western: "West only",
};
const checks = ["grain", "status", "refund timing", "currency", "timezone", "owner"] as const;
type Check = (typeof checks)[number];

export type ReportBinding = {
  schema_name: string;
  tables: Record<string, { table: string; columns: Record<string, string> }>;
  groups: Record<string, string>;
};

export type RetailSetup = {
  binding: ReportBinding;
  confirmed: Partial<Record<Check, boolean>>;
};

function mappingIssue({ schema_name, tables, groups }: ReportBinding) {
  const { table, columns } = tables.orders;
  const names = Object.keys(fields).map((field) => columns[field]);
  if (![schema_name, table, ...names].every((name) => name?.trim()))
    return "Enter the schema, table and all seven column names.";
  if (new Set(names).size !== names.length) return "Use a different column for each field.";
  const ids = Object.keys(roles).map((role) => groups[role]);
  if (!ids.every((id) => id?.trim())) return "Enter the three existing group IDs.";
  if (new Set(ids).size !== ids.length) return "Use a different group for each role.";
}

export function retailReady({ binding, confirmed }: RetailSetup) {
  return !mappingIssue(binding) && checks.every((key) => confirmed[key]);
}

const grid = {
  display: "grid",
  gap: 10,
  gridTemplateColumns: "repeat(auto-fit, minmax(min(200px, 100%), 1fr))",
};

export function RetailTemplate({
  setup,
  dashboard,
  busy,
  onChange,
}: {
  setup: RetailSetup;
  dashboard: { as_of: string };
  busy: boolean;
  onChange: (next: RetailSetup) => void;
}) {
  const { binding, confirmed } = setup;
  const { orders } = binding.tables;
  const { columns } = orders;
  const issue = mappingIssue(binding);
  const statements: Record<Check, string> = {
    grain: `There is one row per order. Every row has a unique ID in ${columns.order_id}.`,
    status: `Only “completed” in ${columns.status} contributes to net sales. “cancelled” orders count separately and contribute no revenue.`,
    "refund timing": `Count sales on ${columns.order_date}. Subtract refunds on ${columns.refund_date}, even for earlier orders.`,
    currency: `${columns.order_cents} and ${columns.refund_cents} both store whole USD cents.`,
    timezone: "Order and refund dates are UTC calendar dates. Both ends of the period are included.",
    owner: `I confirm ${binding.groups.steward || "the steward group"} owns this report. Stewardship alone grants no reader access.`,
  };

  function edit(patch: Partial<ReportBinding>) {
    onChange({ binding: { ...binding, ...patch }, confirmed: {} });
  }

  return (
    <section data-testid="retail-setup" style={{ display: "grid", gap: 10 }}>
      <div>
        Net sales = completed sales − posted refunds · As of {formatDateAs(dashboard.as_of, "DD MMM YYYY")}
      </div>
      <strong>1. Match the order fields to your source</strong>
      <div style={grid}>
        <label>
          Schema
          <Input
            aria-label="Retail schema"
            disabled={busy}
            value={binding.schema_name}
            onChange={(e) => edit({ schema_name: e.target.value })}
          />
        </label>
        <label>
          Orders table
          <Input
            aria-label="Retail table"
            disabled={busy}
            value={orders.table}
            onChange={(e) => edit({ tables: { orders: { ...orders, table: e.target.value } } })}
          />
        </label>
      </div>
      <div style={grid}>
        {Object.entries(fields).map(([field, kind]) => (
          <label key={field}>
            {field} · {kind}
            <Input
              aria-label={`Column ${field}`}
              disabled={busy}
              value={columns[field] ?? ""}
              onChange={(e) => {
                const next = { ...columns, [field]: e.target.value };
                edit({ tables: { orders: { ...orders, columns: next } } });
              }}
            />
          </label>
        ))}
      </div>
      <strong>2. Map each role to a different existing group ID</strong>
      <div>
        The western group sees rows where {columns.region || "region"} equals “West”. Source access
        rules still apply to both reader groups.
      </div>
      <div style={grid}>
        {Object.entries(roles).map(([role, description]) => (
          <label key={role}>
            {description} · {role}
            <Input
              aria-label={`Group ${role}`}
              disabled={busy}
              value={binding.groups[role] ?? ""}
              onChange={(e) => edit({ groups: { ...binding.groups, [role]: e.target.value } })}
            />
          </label>
        ))}
      </div>
      <strong>3. Confirm the rules for this mapping</strong>
      <div role="status">{issue || "Changing a field or group clears these confirmations."}</div>
      {checks.map((key) => (
        <label key={key} style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
          <Checkbox
            aria-label={`Confirm ${key}`}
            title={statements[key]}
            disabled={busy || !!issue}
            checked={!!confirmed[key]}
            onChange={(e) =>
              onChange({ binding, confirmed: { ...confirmed, [key]: e.target.checked } })
            }
          />
          <span>{statements[key]}</span>
        </label>
      ))}
    </section>
  );
}
