import type { ResolvedSpec } from "./resolveSpec";

// Read only the plotted channels of a resolved tier-one spec. Never send the
// entire grid, guess a measure, fill gaps or shorten an ambiguous category.
type Field = {
  field?: string; type?: string; aggregate?: string; stack?: unknown;
  axis?: { title?: string; format?: string }; scale?: { type?: string };
};
type Layer = {
  data?: { values?: Record<string, unknown>[] };
  mark?: { type?: string };
  transform?: unknown[];
  layer?: Layer[];
  encoding?: Record<string, Field>;
  title?: unknown;
  usermeta?: { hover?: { label?: string; prefix?: string; format?: string; pct?: boolean } };
};

function label(value: unknown): string | null {
  if (typeof value !== "string" && typeof value !== "number") return null;
  const s = String(value);
  return s.trim() && s.length <= 20 && !/[\r\n]/.test(s) ? s : null;
}

export function slackBlock({ spec, resolved }: ResolvedSpec, title: string, rowCount: number) {
  const root: Layer = spec;
  const rows = root.data?.values;
  if (!rows?.length || rows.length !== rowCount || root.transform?.length ||
      (root.title && typeof root.title !== "string")) return null;
  const layer = root.layer?.[0] ?? root;
  const mark = (layer.layer?.[0] ?? layer).mark?.type;
  if (layer.transform?.length || (layer !== root && layer.data)) return null;
  const enc = { ...root.encoding, ...layer.encoding };
  const pie = mark === "arc" && resolved === "pie";
  if (!pie && mark !== "bar" && mark !== "line" && mark !== "area") return null;
  if (!["bar", "bar_vertical", "bar_horizontal", "grouped-bar", "line", "multi-line", "area", "pie"].includes(resolved)) return null;
  const horizontal = enc.x?.type === "quantitative" && mark === "bar";
  const band = pie ? enc.color : horizontal ? enc.y : enc.x;
  const measure = pie ? enc.theta : horizontal ? enc.x : enc.y;
  const split = pie ? undefined : enc.color?.field;
  if (!band?.field || !measure?.field || measure.aggregate || measure.scale?.type === "log" ||
      (!pie && measure.stack) || enc.y2 || enc.x2 || (split && enc.color.type !== "nominal")) return null;
  const hover = root.usermeta?.hover;
  const name = hover?.label || measure.axis?.title || measure.field.replace(/_/g, " ");
  const categories = new Set<string>();
  const series = new Map<string, Map<string, number>>();
  for (const row of rows) {
    // Midnight UTC from a warehouse often occupies 25 characters. Keep the
    // complete calendar day and never shorten sub-day or non-UTC timestamps.
    const rawKey = row[band.field];
    const midnight = typeof rawKey === "string" && /^(\d{4}-\d\d-\d\d)[ T]00:00:00(?:\.0+)?(?:Z|\+00:00)$/.exec(rawKey);
    const key = label(midnight ? midnight[1] : rawKey);
    const group = split ? label(row[split]) : pie ? "Slices" : label(name);
    const raw = row[measure.field];
    const value = typeof raw === "string" && raw.trim() ? Number(raw) : raw;
    if (!key || !group || typeof value !== "number" || !Number.isFinite(value) ||
        (pie && value <= 0) || series.get(group)?.has(key)) return null;
    categories.add(key);
    if (!series.has(group)) series.set(group, new Map());
    series.get(group)!.set(key, value);
  }
  if (categories.size > (pie ? 12 : 20) || series.size > 12 ||
      rows.length !== categories.size * series.size) return null;
  const labels = [...categories];
  // Vega orders the temporal axis at draw time. Slack uses array order.
  if (!pie && band.type === "temporal" && labels.every(s => /^\d{4}-\d\d-\d\d$/.test(s))) labels.sort();
  const lines = Array.from(series, ([name, points]) => ({
    name, data: labels.map(label => ({ label, value: points.get(label)! })),
  }));
  const heading = title.trim() || name;
  const x = band.axis?.title || band.field.replace(/_/g, " ");
  const y = [hover?.prefix, name, hover?.pct ? "(fraction)" : ""]
    .filter(Boolean).join(" ");
  return {
    type: "data_visualization",
    title: heading.length <= 50 ? heading : name.slice(0, 50),
    chart: pie ? { type: "pie", segments: lines[0].data } : {
      type: mark, series: lines, axis_config: { categories: labels,
        x_label: x.length <= 50 ? x : "Category", y_label: y.length <= 50 ? y : "Value" },
    },
  };
}
