import { catalog, type Profile } from "@/lib/profiles";
import { NAV_DESTINATIONS } from "@/lib/navDestinations";

const aliases: Record<string, string[]> = {
  intelligence: ["brief", "briefings", "scorecard", "health"],
  conversations: ["ask", "chat", "coworker", "conversations", "history", "agent runs"],
  canvases: ["canvas", "data canvases"],
  dashboards: ["dashboard", "app", "reports"],
  builder: ["sql", "query builder", "sql builder", "queries", "query editor"],
  catalog: ["catalogue", "data catalog", "connections"],
  spreadsheets: ["sheets", "sheet", "spreadsheet"],
  schedules: ["alerts", "monitors", "monitoring", "delivery"],
  semantic: ["metrics", "definitions", "semantic layer"],
  record: ["decisions", "evidence"],
  workers: ["worker capacity", "background jobs", "compute", "job queue"],
  "agentic-ops": ["agents", "agent operations", "automations"],
  "ai-factory": ["model training"],
  security: ["audit"],
  documents: ["docs"],
};

const unique = (values: string[]) => Array.from(new Set(values));
const clean = (text: string) => text.trim().replace(/\s+/g, " ");
const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const finance = {
  name: "Finance", perspective: "Finance", landing: "intelligence",
  items: ["intelligence", "dashboards", "conversations", "spreadsheets", "record", "schedules"],
  focus: ["Revenue", "Gross margin", "Budget variance", "Cash flow"],
  subscriptions: ["Budget exceptions", "Margin changes"],
};
const sales = {
  name: "Regional sales", perspective: "Regional sales", landing: "dashboards",
  items: ["dashboards", "conversations", "canvases", "intelligence", "schedules"],
  focus: ["Revenue", "Quota attainment", "Pipeline", "Win rate"],
  subscriptions: ["Regional performance", "Pipeline risk"],
};

function topics(prompt: string, trigger: RegExp): string[] {
  const tail = prompt.split(trigger)[1];
  if (!tail) return [];
  const list = tail.split(/[.;\n]|\b(?:with|without|except|but|no|subscriptions?|alerts? (?:for|on)|(?:and )?(?:add|include|remove|show|hide|exclude|start|land|open|put|move|subscribe|track|focus|prioriti[sz]e|recommend|send|keep))\b/i)[0];
  return unique(list.split(/,|\band\b|\s+&\s+/i).map(s => clean(s).slice(0, 160)).filter(Boolean)).slice(0, 8);
}

/** Local draft only. Preserve assignments, revision and identity. Never invent resource ids. */
export function proposeProfile(prompt: string, base: Profile): Profile {
  const text = prompt.trim();
  if (!text) return structuredClone(base);
  const draft = structuredClone(base);
  const known = new Set<string>(catalog.map(t => t.id));
  const names = new Map<string, string[]>();
  for (const group of NAV_DESTINATIONS) {
    if (group.id === "home") continue;
    const ids = group.sections.map(t => t.id).filter(id => known.has(id));
    names.set(group.label.toLowerCase(), ids);
    if (group.id === "admin") names.set("administration", ids);
  }
  for (const { id, label } of catalog) {
    for (const word of [id, label, base.labels[id], ...(aliases[id] ?? [])]) {
      if (word?.trim()) names.set(clean(word).toLowerCase(), [id]);
    }
  }

  // A metric such as "sales" in a list of KPIs does not select a sales role.
  const audience = text.split(/\b(?:track(?:s|ing)?|focus|prioriti[sz]e|subscribe|metrics?|care about)\b/i)[0];
  const role = /\b(?:finance|financial|cfo|fp&a|accounting|controller)\b/i.test(audience) ? finance
    : /\b(?:sales|territory managers?|regional managers?)\b/i.test(audience) ? sales : undefined;
  const focus = topics(text, /\b(?:focus(?:ed|ing)? on|focus metrics|focus|cares? about|tracking|tracks?|prioriti[sz](?:e|ing)|metrics?\s*:)\s*:?\s*/i);
  const subscriptions = topics(text, /\b(?:subscribe(?: to)?|subscriptions?|recommend(?:ed)? topics|alerts? (?:on|for))\s*:?\s*/i);
  if (role) {
    draft.name = role.name;
    draft.perspective = role.perspective;
    draft.focus = [...role.focus];
    draft.subscriptions = [...role.subscriptions];
    draft.landing = role.landing;
  }
  if (focus.length) draft.focus = focus;
  if (subscriptions.length) draft.subscriptions = subscriptions;
  const name = text.match(/\b(?:named|called)\s+["“]?([^"”,.;\n]+?)(?=\s+(?:with|for|that|who)\b|["”,.;\n]|$)/i)?.[1];
  if (name) draft.name = clean(name).slice(0, 160);
  const perspective = text.match(/\b(?:perspective|lens)\s*[:=]\s*([^,.;\n]+)/i)?.[1];
  if (perspective) draft.perspective = clean(perspective).slice(0, 240);
  const mode = text.match(/\b(locked|flexible|personal)\b/i)?.[1];
  if (mode) draft.mode = mode.toLowerCase() as Profile["mode"];

  const required = unique(["home", "inbox", ...base.required.filter(id => known.has(id))]);
  const mentioned: string[] = [], front: string[] = [], last: string[] = [];
  const excluded = new Set<string>();
  const relations: { id: string; after: boolean; anchor: string }[] = [];
  const words = [...names.keys()].sort((a, b) => b.length - a.length).map(escape).join("|");
  const matches = Array.from(text.toLowerCase().matchAll(new RegExp(`\\b(?:${words})\\b`, "g")));
  let removing = false, landing = false, only = false, ordering = false, previous = "";
  let end = 0;
  for (const hit of matches) {
    const gap = text.slice(end, hit.index).toLowerCase();
    end = hit.index! + hit[0].length;
    const suffix = text.slice(end).toLowerCase();
    const ids = names.get(hit[0])!;
    if (!ids.length) continue;
    if (/[.;\n]/.test(gap)) {
      removing = ordering = false;
      previous = "";
    }
    const commands = gap.match(/\b(?:hide|remove|exclude|excluding|without|except|no|omit|drop|don['’]t (?:show|include)|do not (?:show|include)|not|leave out|add|include|show|keep|enable|put|move|then|with|start|land|open|only|order|first)\b/g);
    if (commands) removing = /^(?:hide|remove|exclud\w*|without|except|no|omit|drop|don['’]t (?:show|include)|do not (?:show|include)|not|leave out)$/.test(commands.at(-1)!);
    // "Track metrics" and "right now" do not request navigation changes.
    if (hit[0] === "metrics" && (/\b(?:track|focus on)\s*$/.test(gap) || /^\s*:/.test(suffix))) continue;
    if (hit[0] === "now" && /right\s*$/.test(gap)) continue;
    if (!commands && /^\s+(?:first|last|at the top|at the bottom)\b/.test(suffix)) removing = false;
    if (removing || /^\s+(?:hidden|removed|excluded|off)\b/.test(suffix)) {
      ids.forEach(id => excluded.add(id));
      continue;
    }
    if (/\bonly\b/.test(gap) || /^\s+only\b/.test(suffix)) only = true;
    if (/\b(?:start(?:s|ing)? (?:on|at|with|in)|land(?:s|ing)?(?: page)?(?: on| is| to)?|open(?:s)?(?: on| to)?|default(?: page)?(?: to| is)?)\s*:?\s*(?:the )?$/.test(gap)
        || /^\s+(?:as (?:the )?)?(?:landing|default)\b/.test(suffix)) {
      draft.landing = ids[0];
      landing = true;
    }
    if (previous && !ordering && /\b(?:then|followed by)\b/.test(gap)) front.push(...mentioned);
    if (/\b(?:first|order|then|followed by)\b/.test(gap) || /^\s+(?:first|at the top)\b/.test(suffix)) ordering = true;
    for (const id of ids) {
      excluded.delete(id);
      mentioned.push(id);
      if (/^\s+(?:last|at the bottom)\b/.test(suffix)) last.push(id);
      else if (ordering) front.push(id);
    }
    if (previous && /\b(?:before|after)\s+(?:the )?$/.test(gap)) {
      relations.push({ id: previous, after: gap.includes("after"), anchor: ids[0] });
    }
    previous = ids[0];
  }

  // A published draft cannot have personal hidden entries. Omit them unless
  // explicitly added, required or selected as the landing page.
  for (const id of base.hidden ?? []) {
    if (!mentioned.includes(id) && id !== draft.landing) excluded.add(id);
  }
  const original = base.sections.flatMap(s => s.items);
  const defaults = only ? [] : role ? role.items : original;
  const lead = front.length ? front : landing ? [draft.landing] : role || only ? required : original;
  const selected = unique([...lead, ...mentioned, ...required, ...defaults])
    .filter(id => known.has(id) && (!excluded.has(id) || required.includes(id)));
  const visible = (id: string) => selected.includes(id);
  if (!visible(draft.landing)) draft.landing = "home";
  for (const { id, after, anchor } of relations) {
    if (id === anchor || !visible(id) || !visible(anchor)) continue;
    selected.splice(selected.indexOf(id), 1);
    selected.splice(selected.indexOf(anchor) + Number(after), 0, id);
  }
  for (const id of last.filter(visible)) selected.push(...selected.splice(selected.indexOf(id), 1));

  draft.required = required;
  draft.labels = Object.fromEntries(Object.entries(base.labels).filter(([id]) => visible(id)));
  draft.hidden = [];
  draft.sections = [];
  for (const id of selected) {
    const label = role || only || front.length || relations.length || last.length || landing
      ? role?.name ?? "Menu" : base.sections.find(s => s.items.includes(id))?.label ?? "More";
    if (draft.sections.at(-1)?.label !== label) draft.sections.push({ label, items: [] });
    draft.sections.at(-1)!.items.push(id);
  }
  const paths = { canvas: "canvases", dashboard: "dashboards", agent: "agentic-ops" };
  draft.pins = draft.pins.filter(p => visible(paths[p.kind]));
  draft.widgets = unique([...draft.widgets, "needs", ...(role || mentioned.includes("intelligence") ? ["briefing"] : [])])
    .filter(k => ["needs", "pins", "recent"].includes(k) || (k === "briefing" && visible("intelligence")));
  if (role || focus.length) draft.onboarding = `Review ${draft.focus.slice(0, 2).join(" and ")} and investigate the largest changes.`;
  return draft;
}
