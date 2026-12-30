/**
 * The Record's client (the 2027 study §G) — claims, inquiries, decisions, scenarios, missions,
 * corrections, the authority table, the attention budget and the ledger API's read side.
 *
 * These doors return the ledger's own entries as plain objects, so the generated client carries
 * no shape for them; the types here are read off `pramanyx/record/*.py` and the routers that serve
 * them. A refusal's reason is the server's sentence — `RecordError.message` carries `detail`
 * through, so a screen can say why something was refused instead of "request failed".
 */
import { getApiBase } from "./config";
import { byWho } from "./names";

export class RecordError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function read<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${getApiBase()}${path}`, init);
  if (!res.ok) {
    let detail = "";
    try {
      const body = await res.json();
      detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body?.detail ?? "");
    } catch {
      detail = "";
    }
    throw new RecordError(res.status, detail || `The request failed (${res.status})`);
  }
  return res.json();
}

function send<T>(path: string, body?: unknown, method = "POST"): Promise<T> {
  return read<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function qs(params: Record<string, string | number | boolean | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

// ── claims ───────────────────────────────────────────────────────────────────────────────

export type ClaimKind =
  | "observation" | "finding" | "reading" | "definition" | "hypothesis" | "prediction" | "said" | "cause";

export interface ClaimWarrant {
  kind: "run" | "document" | "attestation" | "claim" | "conversation" | "meeting" | "query_history";
  ref: string;
  detail: string;
  excerpt?: string;
  reproducible: boolean | null;
  why_not: string;
}

export interface ClaimConfidence {
  reference_class: string;
  hit_rate: number | null;
  n: number;
  scope: string;
  note: string;
}

/** One link across connections, cited on a claim's page: the two types, the far connection, and
 *  the newest claims about the far type. `withheld`: the reader may not see the far connection, so
 *  nothing of it is named. Read from declarations and the Record — no statement runs anywhere.
 *  Served by the ontology's own door (`getClaimCrossLinks`), which alone opens an organisation's
 *  ontology; a claim's own read does not carry it. */
export interface ClaimCrossLink {
  domain: string;
  relationship: string;
  name: string;
  near_type: string;
  far_type: string;
  far_connection: string;
  cardinality: string;
  withheld: boolean;
  far_claims_total: number;
  far_claims: { id: string; text: string; kind: string; tier: string; status: string; as_of: string }[];
}

export interface Claim {
  id: string;
  key: string;
  version: number;
  kind: ClaimKind;
  about: { kind: string; key: string };
  statement: {
    text: string; metric: string; value: number | null; unit: string;
    range_start: string; range_end: string; object_set: string;
  };
  tier: string;
  status: "Final" | "Provisional" | "To date";
  as_of: string;
  valid_from: string;
  valid_until: string;
  warrants: ClaimWarrant[];
  falsifier: string;
  next_check: string;
  owner: string;
  author: string;
  author_kind: "person" | "agent" | "system";
  definition_version: string;
  state: string;
  extra: Record<string, unknown>;
  recorded_at: string;
  supersedes: string;
  superseded_by: string;
  confidence: ClaimConfidence | null;
  /** Why no confidence is counted for this claim's class yet — present when `confidence` is null. */
  confidence_note?: string;
  /** Present on the single-claim read: the decisions that cite this claim. */
  relied_on_by?: string[];
  /** Present on the single-claim read: every gate decision on a message that cited the answer
   *  behind this claim — and, when there is nothing to read, why. */
  told?: ToldRow[];
  told_note?: string;
}

/** One message that left (or was held) citing an answer. */
export interface ToldRow {
  at: string; state: string; kind: string; target: string; addressed_to: string; by: string;
  verdict: string; departure_id: string;
}

/** What marking a claim wrong set in motion, beside the claim's new version. */
export interface MarkedWrong extends Claim {
  superseded: string;
  woke_inquiries: string[];
  reopened_decisions: string[];
}

export interface ClaimFilter {
  kind?: string; about_kind?: string; about_key?: string; connection_id?: string;
  state?: string; as_of?: string; limit?: number;
}

export const listClaims = (f: ClaimFilter = {}) => read<Claim[]>(`/record/claims${qs({ ...f })}`);
export const getClaim = (id: string) => read<Claim>(`/record/claims/${encodeURIComponent(id)}`);
export const getClaimVersions = (id: string) => read<Claim[]>(`/record/claims/${encodeURIComponent(id)}/versions`);
/** The declared links from a claim's types into other connections, across every domain the
 *  organisation has declared anything in. */
export const getClaimCrossLinks = (id: string) =>
  read<{ links: ClaimCrossLink[] }>(`/ontology/claim-links/${encodeURIComponent(id)}`).then(r => r.links ?? []);
export const markClaimWrong = (id: string, body: { corrected?: string; why?: string; by?: string }) =>
  send<MarkedWrong>(`/record/claims/${encodeURIComponent(id)}/wrong`, body);

/** A person says a measured claim is right: restated at tier `approved`, their word (2026-11-17). */
export const confirmClaim = (id: string, body: { why?: string } = {}) =>
  send<Claim & { superseded: string }>(`/record/claims/${encodeURIComponent(id)}/right`, body);

/** The kinds a person confirms here — what a run measured or found — and only while measured. */
export const CONFIRMABLE_KINDS = ["observation", "finding", "reading", "cause"];
export const confirmable = (c: Pick<Claim, "kind" | "tier" | "state">) =>
  CONFIRMABLE_KINDS.includes(c.kind) && c.tier === "measured" && c.state !== "withdrawn";

// ── inquiries ────────────────────────────────────────────────────────────────────────────

export type RunVerdictKind =
  | "answered" | "contradicted" | "no_data" | "no_definition" | "withheld" | "out_of_budget" | "tool_failed";

export interface RunNote { run: string; verdict: string; why: string; at: string }

export interface Inquiry {
  id: string;
  key: string;
  version: number;
  question: string;
  subject: string;
  connection_id: string;
  opened_by: string;
  hypotheses: string[];
  runs: RunNote[];
  claims: string[];
  open: { what: string; settled_by: string }[];
  decisions: string[];
  state: "open" | "waiting" | "closed";
  waiting_for: string;
  closed_as: string;
  next_check: string;
  woke: Record<string, unknown>[];
  refused: Record<string, unknown>[];
  lessons: { believed: string; turned_out: string }[];
  opened_at: string;
  extra: Record<string, unknown>;
  recorded_at: string;
  /** The version that replaced this one — "" on the current version. */
  superseded_by: string;
}

export interface InquiryDetail extends Inquiry {
  /** Each hypothesis as it stands now — the latest version, once. */
  hypothesis_claims: Claim[];
  /** What it established, as it stands now; `restated_since` when that is not how it was cited. */
  established_claims: (Claim & { cited_as: string; restated_since: boolean })[];
  run_verdicts: { run: string; verdict: string; why: string; at?: string }[];
}

export type VerdictTallies = Record<RunVerdictKind, number>;

export const listInquiries = (f: { connection_id?: string; state?: string; due?: boolean; limit?: number } = {}) =>
  read<Inquiry[]>(`/record/inquiries${qs({ ...f })}`);
export const getInquiry = (id: string) => read<InquiryDetail>(`/record/inquiries/${encodeURIComponent(id)}`);
export const getRunVerdicts = (connectionId?: string) =>
  read<VerdictTallies>(`/record/inquiries/verdicts${qs({ connection_id: connectionId })}`);
export const proposeInquiryRun = (id: string) =>
  send<InquiryDetail>(`/record/inquiries/${encodeURIComponent(id)}/propose`);
export const closeInquiry = (id: string, closedAs: string, lessons: { believed: string; turned_out: string }[]) =>
  send<InquiryDetail>(`/record/inquiries/${encodeURIComponent(id)}/close`, { closed_as: closedAs, lessons });

/** What the Record already holds as refuted that a new hypothesis resembles — said beside it. */
export interface ResemblesRefuted { hypothesis: string; refuted_by: string; refuted_on: string; overlap: number; evidence: string }

export const addInquiryHypothesis = (id: string, text: string, by?: string) =>
  send<InquiryDetail & { resembles_refuted: ResemblesRefuted | null }>(
    `/record/inquiries/${encodeURIComponent(id)}/hypothesis`, { text, by });
export const handInquiry = (id: string, owner: string, by?: string) =>
  send<InquiryDetail>(`/record/inquiries/${encodeURIComponent(id)}/owner`, { owner, by });
export const setInquiryNextCheck = (id: string, on: string, waitingFor = "", by?: string) =>
  send<InquiryDetail>(`/record/inquiries/${encodeURIComponent(id)}/next-check`, { on, waiting_for: waitingFor, by });

// ── decisions, outcomes, scenarios ───────────────────────────────────────────────────────

export interface DecisionOption {
  id: string; description: string; predictions: string[]; cost: string; reversibility: string; actor: string;
}

export interface Decision {
  id: string;
  key: string;
  version: number;
  question: string;
  owner: string;
  approvers: string[];
  options: DecisionOption[];
  chosen: string;
  dissent: { who: string; why: string }[];
  relied_on: string[];
  objective: string;
  decided_at: string;
  decided_by: string;
  review_on: string;
  expectation_claim: string;
  actions: string[];
  outcome: string;
  reopened_by: string;
  source: { kind: string; ref: string; detail: string };
  connection_id: string;
  extra: Record<string, unknown>;
  recorded_at: string;
  /** The version that replaced this one — "" on the current version. */
  superseded_by: string;
  /** The verdict of its outcome, on a list's rows; "" before its review. */
  outcome_verdict?: OutcomeVerdict | "";
  /** The declared kind of decision it is (`decision_kind:<slug>`); "" when none was named. */
  kind?: string;
}

/** ``missed`` — a hold that moved outside its band: it named no wanted side, so neither better nor worse. */
export type OutcomeVerdict = "as_expected" | "better" | "worse" | "missed" | "cannot_tell";

export interface Outcome {
  extra?: { measurement_scope?: string };
  id: string;
  of: string;
  measured_on: string;
  actual: number | null;
  baseline: number | null;
  effect: { value: number | null; low: number | null; high: number | null; method: string };
  verdict: OutcomeVerdict;
  why: string;
  against_expectation: string;
  writes_back: string[];
  measured_by: string;
  recorded_at: string;
}

export interface DecisionDetail extends Decision {
  relied_on_claims: Claim[];
  expectation: Claim | null;
  outcome_record: Outcome | null;
  /** What replaced the claim it stood on, while the decision is reopened and unanswered. */
  reopened_by_claim: Claim | null;
  /** Its address for mail, inbound only — "" with a note saying what the install has not set when it has none. */
  email?: { address: string; note: string };
  /** The Google files read onto it so far, and what is missing before one can be ("" once nothing is): the install's
   *  Google OAuth client, or the reader's grant on the Google Drive comments card. */
  google?: { files: string[]; missing: string };
}

export interface ExpectationIn {
  metric: string; direction?: string; low?: number | null; mid?: number | null; high?: number | null;
  unit?: string; coverage?: number; settles_on?: string; text?: string;
  /** One part of the metric — `category = Jeans` — read against the rest of its group at review (PENDING 57). */
  segment_dimension?: string; segment_value?: string;
}

export interface DeclareDecisionBody {
  question: string;
  chosen: string;
  options?: string[];
  owner?: string;
  dissent?: { who: string; why: string }[];
  relied_on?: string[];
  objective?: string;
  connection_id?: string;
  /** When it was decided, for a decision taken before today. */
  decided_at?: string;
  decided_by?: string;
  review_on?: string;
  expectation?: ExpectationIn | null;
  note?: string;
  /** The Explorer finding it was decided on: the server cites the finding's claim (PENDING 57, decision loop on). */
  finding_id?: string;
  schema_name?: string;
  /** The run whose answer it was decided on (a dashboard Question's, a chat answer): the server cites its claims. */
  run_id?: string;
  /** The Briefing figure it was decided on: the server measures it for these days and books that reading to cite. */
  figure?: { metric: string; start: string; end: string };
  /** The declared kind of decision it is: its rules hold at the door. */
  kind?: string;
  /** Who approves it: `email:<address>` (who can approve by mail) or `person:<name>`. */
  approvers?: string[];
}

export interface OutcomeBody {
  measured_on: string; actual?: number | null; baseline?: number | null; verdict: OutcomeVerdict;
  why?: string; against_expectation?: string;
  /** The measured effect against the baseline — what a later decision of this kind is projected from. */
  effect_value?: number | null;
  /** The person booking it, when no sign-in names them. */
  measured_by?: string;
}

export interface Projection {
  method: string; tier: string; value: number | null; low: number | null; high: number | null;
  coverage: number | null; unit: string; must_say: string[]; backtest: Record<string, unknown>;
  inputs: Record<string, unknown>; claim: string; note: string;
}

export interface Scenario {
  id: string;
  for_kind: string;
  for_id: string;
  question: string;
  assumptions: { variable: string; value: number | null; source: string; by: string; text: string; claim: string }[];
  predictions: string[];
  limits: string[];
  methods: string[];
  tier: string;
  connection_id: string;
  recorded_at: string;
}

/** A past decision that asked the same question, with its measured effect. */
export interface PastCase {
  outcome: string; decision: string; effect: number; verdict: string; measured_on: string; method: string;
  question: string; matched_on: string;
}

export interface ScenarioBody {
  method: "identity" | "declared" | "history" | "intervention";
  metric: string;
  settles_on?: string;
  direction?: string;
  unit?: string;
  formula?: string;
  inputs?: Record<string, number>;
  varied?: string[];
  assumption?: { variable: string; value: number | null; by?: string; text?: string; unit?: string; low?: number | null; high?: number | null };
  limits?: string[];
  question?: string;
  /** The person projecting, when no sign-in names them. */
  by?: string;
}

export interface CalibrationRow {
  method: string; metric: string; author: string; n: number; inside: number; above: number; below: number;
  cannot_tell: number; coverage_observed: number | null; coverage_stated: number | null; signed_error: number | null;
}

export const listDecisions = (f: { connection_id?: string; due?: boolean; limit?: number } = {}) =>
  read<Decision[]>(`/record/decisions${qs({ ...f })}`);
export const getDecision = (id: string) => read<DecisionDetail>(`/record/decisions/${encodeURIComponent(id)}`);
export const declareDecision = (body: DeclareDecisionBody) => send<DecisionDetail>("/record/decisions", body);
export const bookOutcome = (id: string, body: OutcomeBody) =>
  send<{ outcome_id: string; decision: Decision | null }>(`/record/decisions/${encodeURIComponent(id)}/outcome`, body);
export const listScenarios = (decisionId: string) =>
  read<{ scenarios: Scenario[]; predictions: (Claim & { booked_as: string })[] }>(
    `/record/decisions/${encodeURIComponent(decisionId)}/scenarios`);
export const amendDecision = (id: string, body: { option?: string; dissent?: { who: string; why: string }; by?: string }) =>
  send<DecisionDetail>(`/record/decisions/${encodeURIComponent(id)}/amend`, body);
export const decisionStands = (id: string, why: string, by?: string) =>
  send<DecisionDetail>(`/record/decisions/${encodeURIComponent(id)}/stands`, { why, by });
export const getPastCases = (decisionId: string, metric: string) =>
  read<{ cases: PastCase[]; needed: number; measurable: boolean | null }>(
    `/record/decisions/${encodeURIComponent(decisionId)}/cases${qs({ metric })}`);
export const bookScenario = (decisionId: string, body: ScenarioBody) =>
  send<{ scenario: Scenario; projection: Projection; prediction: Claim | null }>(
    `/record/decisions/${encodeURIComponent(decisionId)}/scenario`, body);
export const getCalibration = (connectionId?: string) =>
  read<CalibrationRow[]>(`/record/calibration${qs({ connection_id: connectionId })}`);

/** The study's North Star for one quarter (Track G5, `record/north_star.py`): loops closed · calibration error,
 *  each with its n; every outcome that did not close names the rule it failed. */
export interface NorthStarLoop {
  decision: string; question: string; owner: string; outcome_written: string; verdict: string;
  /** Set on a loop that did not close: the full sentence, and the rule it names without its dates. */
  not_closed?: string; rule?: string;
}
export interface NorthStarClass {
  method: string; metric: string; judged: number; cannot_tell: number;
  stated?: number; observed?: number; gap: number | null;
}
export interface NorthStar {
  quarter: string; from: string; until: string;
  loops_closed: number; outcomes_written: number; reliance_without_expectation: number;
  closed: NorthStarLoop[]; not_closed: NorthStarLoop[];
  calibration: { error: number | null; n: number; classes: NorthStarClass[] };
  sentence: string;
}
export const getNorthStar = (quarter = "") => read<NorthStar>(`/record/north-star${qs({ quarter })}`);

// ── corrections ──────────────────────────────────────────────────────────────────────────

export type CorrectionKind =
  | "restatement" | "refuted_hypothesis" | "missed_move" | "prediction_outside_interval" | "decision_worse_than_expected";

export interface CorrectionEntry {
  kind: CorrectionKind;
  at: string;
  connection_id: string;
  ref: string;
  believed: string;
  replaced_by: string;
  why: string;
  believed_as_of?: string;
  replaced_as_of?: string;
  decision?: string;
  inquiry?: string;
  run?: string;
  metric?: string;
  method?: string;
}

export interface Corrections {
  counts: Record<CorrectionKind, number>;
  labels: Record<CorrectionKind, string>;
  entries: CorrectionEntry[];
  note: string;
}

export const getCorrections = (f: { connection_id?: string; kind?: string; limit?: number } = {}) =>
  read<Corrections>(`/record/corrections${qs({ ...f })}`);

// ── missions ─────────────────────────────────────────────────────────────────────────────

/** The measurable definition a metric is read by — resolved from the approved metric when absent. */
type MetricSpec = Record<string, unknown> | null;

export interface MissionObjective {
  metric: string; direction: string; target: number | null; unit: string; by_when: string; text: string;
  spec?: MetricSpec;
}
export interface MissionConstraint {
  metric: string; kind: string; limit: number | null; bound: "at_least" | "at_most"; unit: string; text: string;
  spec?: MetricSpec;
}
export interface MissionBudget {
  interruptions_per_week: number; spend_per_month: number | null; spend_unit: string;
  authority_ceiling: Record<string, number>;
}
export interface MissionWatch { kind: string; ref: string; label: string }

export interface Mission {
  id: string;
  key: string;
  version: number;
  name: string;
  objective: MissionObjective;
  constraints: MissionConstraint[];
  scope: { domain: string; segment: string; connections: string[] };
  owner: string;
  budget: MissionBudget;
  watches: MissionWatch[];
  review: { cadence: string; next_report_on: string; last_report: string; reports: string[] };
  state: "proposed" | "active" | "paused" | "met" | "retired";
  written_by: string;
  opened_at: string;
  history: Record<string, unknown>[];
  recorded_at: string;
  /** The version that replaced this one — "" on the current version. */
  superseded_by: string;
  interruptions_this_week: number;
  /** Whether the loop reads it: active and owned. */
  runs: boolean;
  runs_note?: string;
}

export interface MissionDetail extends Mission {
  requested_version: number;
  reports: { id: string; period: { from: string; to: string } | null; headline: string | null; verdict: string | null }[];
}

export interface MissionReport {
  mission: string;
  name: string;
  owner: string;
  state: string;
  period: { from: string; to: string; days: number; cadence: string };
  headline: string;
  objective: MissionObjective & {
    measurable: boolean; note?: string; verdict: string; why: string;
    actual?: number | null; baseline?: number | null; low?: number | null; high?: number | null;
  };
  constraints: { metric: string; kind: string; limit: number | null; bound: string; held: boolean | null; note: string; actual: number | null; window: string }[];
  watches: (MissionWatch & { state: string })[];
  opened: { inquiries: number; by_state: Record<string, number>; ids: string[] };
  decided: { id?: string; question?: string; chosen?: string; verdict?: string; outcome?: string; review_on?: string }[];
  cost: {
    interruptions: number; interruptions_budgeted: number; held: number;
    actions_by_level: Record<string, number>; demotions: unknown[];
    spend: { amount: number | null; unit: string; tokens: number; llm_calls: number; runs: number; unpriced_calls: number; budget: number | null; budget_unit: string; against_budget: string; note: string };
  };
  autonomy: { acted: unknown[]; l5_actions: string[]; note: string };
  lessons: (string | { believed?: string; turned_out?: string })[];
  composed_at: string;
  composed_by: string;
}

export interface MissionBody {
  name: string;
  objective: { metric: string; direction?: string; target?: number | null; unit?: string; by_when?: string; text?: string; spec?: MetricSpec };
  constraints?: { metric: string; kind?: string; limit?: number | null; bound?: string; unit?: string; text?: string; spec?: MetricSpec }[];
  domain?: string;
  segment?: string;
  connections?: string[];
  owner?: string;
  budget?: { interruptions_per_week?: number; spend_per_month?: number | null; spend_unit?: string; authority_ceiling?: Record<string, number> };
  cadence?: string;
  state?: string;
  key?: string;
  watches?: MissionWatch[];
  /** The person writing it, when no sign-in names them. */
  written_by?: string;
}

/** A body a pack ships for a person to write a mission from — it never becomes one on its own. */
export interface MissionTemplate {
  pack: string;
  id: string;
  name: string;
  description: string;
  cadence: string;
  body: Partial<MissionBody>;
  note: string;
}

export const listMissions = (f: { connection_id?: string; state?: string; owner?: string } = {}) =>
  read<Mission[]>(`/record/missions${qs({ ...f })}`);
export const getMission = (id: string) => read<MissionDetail>(`/record/missions/${encodeURIComponent(id)}`);
export const writeMission = (body: MissionBody) => send<Mission>("/record/missions", body);
export const setMissionState = (id: string, state: string, why = "") =>
  send<Mission>(`/record/missions/${encodeURIComponent(id)}/state`, { state, why });
export const getMissionReport = (id: string, compose = false) =>
  read<{ booked: boolean; report: MissionReport | null; note?: string }>(
    `/record/missions/${encodeURIComponent(id)}/report${qs({ compose })}`);
export const getPastMissionReport = (id: string, reportId: string) =>
  read<{ booked: boolean; report: MissionReport | null; note?: string }>(
    `/record/missions/${encodeURIComponent(id)}/reports/${encodeURIComponent(reportId)}`);
/** Report now: composed and booked, and — unless `deliver` is false — sent to the owner through the gate. */
export const reportMissionNow = (id: string, deliver: boolean) =>
  send<{ report_id: string; report: MissionReport; delivery: { door?: string; status?: string; note?: string }; mission: Mission }>(
    `/record/missions/${encodeURIComponent(id)}/report?deliver=${deliver ? "true" : "false"}`);
/** A kind of decision the organisation declared (the decision-framework study §3.1): who approves one, whether it
 *  must say what it expects, when it is reviewed, and the metrics it usually moves. Declared by people only. */
export interface DecisionKind {
  id: string; key: string; version: number; name: string; description: string; approvers: string[];
  expectation_required: boolean; review_days: number; authority_ceiling: number | null; metrics: string[];
  state: "active" | "retired"; declared_by: string; recorded_at: string;
}
export interface DecisionKindBody {
  name: string; description?: string; approvers?: string[]; expectation_required?: boolean; review_days?: number;
  authority_ceiling?: number | null; metrics?: string[]; state?: "active" | "retired";
}
/** What one option of a proposal is predicted to do — from the Record only, or why not. */
export interface ProposalPrediction {
  method: "intervention" | "history"; says: string;
  effect?: number | null; effect_low?: number | null; effect_high?: number | null;
  value?: number | null; low?: number | null; high?: number | null;
}
/** A decision of a declared kind the platform proposes under a mission — composed by code, booked by nobody. */
export interface MissionProposal {
  kind: string; kind_name: string; mission: string; question: string;
  options: { option: string; predicted: ProposalPrediction }[];
  approvers: string[]; expectation_required: boolean; expectation: { metric: string; direction: string };
  review_days: number; connection_id: string; composed_by: string;
}
export const listDecisionKinds = (state?: "active" | "retired") =>
  read<{ kinds: DecisionKind[] }>(`/record/decision-kinds${qs({ state })}`);
export const declareDecisionKind = (body: DecisionKindBody) => send<DecisionKind>("/record/decision-kinds", body);
export const listMissionProposals = (missionId: string) =>
  read<{ mission: string; proposals: MissionProposal[]; objective: Record<string, unknown> }>(
    `/record/missions/${encodeURIComponent(missionId)}/proposals`);

/** One step of a decision's inquiry, as people read it: its why in three layers — a line, a sentence, and the receipt — composed by code. */
export interface InquiryStep {
  kind: string; line: string; why: string; receipt: Record<string, unknown>; at: string; ref: string;
}
export interface InquiryLink { decision: string; question: string; chosen: string; decided_at: string; why: string }
/** A decision read from where it arose to what was learned, forwards and backwards (the decision-framework study §3.1). */
export interface InquiryView {
  decision: string; question: string; connection_id: string;
  stages: { stage: string; words: string; steps: InquiryStep[] }[];
  loops: InquiryStep[]; backwards: InquiryLink[]; forwards: InquiryLink[]; composed_by: string;
}
export const getInquiryView = (ref: string) => read<InquiryView>(`/record/inquiry-view/${encodeURIComponent(ref)}`);

/** A decision the model proposed from a meeting's notes — a proposal, never a fact, until a person confirms it. */
export interface MeetingCandidate {
  id: string; meeting: string; title: string; held_on: string; connection_id: string; question: string; chosen: string;
  options: string[]; said_by: string; quote: string; quote_found: boolean; notes_hash: string;
  status: "proposed" | "confirmed" | "refused"; brought_by: string; decided_as: string; answered_by: string; why: string;
}
export interface MeetingNotesBody { connection_id?: string; title: string; held_on: string; text: string; share_quotes?: boolean }
export const proposeMeetingCandidates = (body: MeetingNotesBody) =>
  send<{ meeting: string; candidates: MeetingCandidate[]; notes_hash: string; cut: string; dropped: number; beyond_cap: number }>(
    "/record/meetings/candidates", body);
export const listMeetingCandidates = (f: { meeting?: string; status?: string; connection_id?: string } = {}) =>
  read<{ candidates: MeetingCandidate[] }>(`/record/meetings/candidates${qs({ ...f })}`);
export const confirmMeetingCandidate = (id: string, body: { chosen?: string; question?: string } = {}) =>
  send<{ candidate: MeetingCandidate; decision: DecisionDetail }>(`/record/meetings/candidates/${encodeURIComponent(id)}/confirm`, body);
export const refuseMeetingCandidate = (id: string, why: string) =>
  send<MeetingCandidate>(`/record/meetings/candidates/${encodeURIComponent(id)}/refuse`, { why });

/** Read the comments of ONE named Google file onto a decision, as later evidence. */
export const readGoogleFileOntoDecision = (decisionId: string, link: string) =>
  send<{ decision: string; file: string; read: number; new: number; already_held: number; more: string }>(
    `/record/decisions/${encodeURIComponent(decisionId)}/google-file`, { link });

export const getMissionTemplates = (connectionId?: string) =>
  read<{ templates: MissionTemplate[]; packs: string[]; note: string }>(
    `/record/missions/templates${qs({ connection_id: connectionId })}`);

// ── set aside: "not now" on what waits on a person ───────────────────────────────────────

export type SetAsideKind = "decision" | "inquiry" | "departure" | "approval" | "knowledge" | "review";

/** One item a person took off the Now list until a day — and, once it is back, why. */
export interface SetAside {
  item_kind: SetAsideKind;
  /** The item's stable name: a decision's or an inquiry's key, a departure's or a proposal's id. */
  ref: string;
  until: string;
  why: string;
  by: string;
  at: string;
  title: string;
  status: "active" | "returned";
  /** Why it is on the list again: its day came, or the record behind it changed. */
  back_because: string;
}

export const getSetAside = () => read<{ today: string; active: SetAside[]; returned: SetAside[] }>("/record/set-aside");
export const setItemAside = (body: { kind: SetAsideKind; ref: string; until: string; why: string; title?: string; by?: string }) =>
  send<SetAside>("/record/set-aside", body);
export const restoreItem = (kind: SetAsideKind, ref: string, by?: string) =>
  send<SetAside>("/record/set-aside/restore", { kind, ref, by });

/** Told to the rail when what waits on a person changed on this page, so its badge re-reads now. */
export const WAITING_CHANGED_EVENT = "pramanyx:waiting-changed";

// ── the attention budget (triage at the departure gate) ──────────────────────────────────

export interface HeldItem {
  departure_id: string; at: string; kind: string; target: string; addressed_to: string;
  by: string; text: string; why: string; triage: string;
}

export interface AttentionBudget {
  addressee: string; week_start: string; slots: number; used: number; left: number;
  held: HeldItem[]; held_count: number; note: string;
  on_hold?: boolean; can_set?: boolean; review?: string;
}

export interface TriageTerm { term: string; label: string; weight: number; read_today: string }

export const getAttentionBudget = (addressee: string) =>
  read<AttentionBudget>(`/attention/budget${qs({ addressee })}`);
export const getAttentionHeld = (addressee?: string) =>
  read<{ week_start: string; held: HeldItem[] }>(`/attention/held${qs({ addressee })}`);
export const getTriageTerms = () => read<{ terms: TriageTerm[]; held_state: string }>("/attention/terms");
export const setAttentionSlots = (addressee: string, slots: number, review?: string) =>
  review ? read<AttentionBudget>("/attention/slots", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Pramanyx-Budget-Review": review },
    body: JSON.stringify({ addressee, slots }),
  }) : send<AttentionBudget>("/attention/slots", { addressee, slots });

// ── the authority table (the action centre) ──────────────────────────────────────────────

/** What the ladder is computed from — a record, not an opinion. */
export interface ActionRecordCounts {
  executions: number; verified: number; failed_verifications: number; unverified: number;
  approved_by_person: number; under_grant: number; undone: number; last_run: string;
}

/** One declared action on one connection: the level it may run at, and why. */
export interface AuthorityLevel {
  action_id: string;
  scope: string;
  level: number;
  label: string;
  /** What the record earned, before any ceiling. */
  earned: number;
  ceiling: number;
  why: string;
  notes: string[];
  record: ActionRecordCounts;
  /** The receipt that granted L4, the entry that took it, the L5 receipt — ids, "" when none. */
  graduation: string;
  demotion: string;
  l5: string;
  /** The ceiling a person set on this action here, outside any mission — null when none stands. */
  person_ceiling: { level: number; by: string; why: string; at: string } | null;
}

export interface AuthorityRow extends AuthorityLevel {
  /** What L4 would still need, one reason a line. */
  graduation_check: string[];
  reversibility: string;
  verification_declared: boolean;
  undo_declared: boolean;
}

export interface AuthorityTable {
  connection_id: string;
  levels: Record<string, string>;
  graduation_n: number;
  l5_n: number;
  actions: AuthorityRow[];
  note: string;
}

export interface AuthorityRecord extends AuthorityLevel {
  graduation_check: { can_graduate: boolean; reasons: string[] };
  executions: ActionExecution[];
}

export interface ActionExecution {
  id?: string;
  entry?: string;
  at?: string;
  actor?: string;
  under?: string;
  status?: string;
  params?: Record<string, unknown>;
  verification?: { status: string; why?: string; sql?: string };
  undo?: { action_id?: string; window_hours?: number; open?: boolean; until?: string; why?: string; fired?: string } | null;
  [k: string]: unknown;
}

export const getAuthorityTable = (connectionId: string) =>
  read<AuthorityTable>(`/authority${qs({ connection_id: connectionId })}`);
export const getAuthorityRecord = (actionId: string, connectionId: string) =>
  read<AuthorityRecord>(`/authority/${encodeURIComponent(actionId)}/record${qs({ connection_id: connectionId })}`);
export const demoteAction = (actionId: string, connectionId: string, why: string, drill = false, by?: string) =>
  send<Record<string, unknown>>(`/authority/${encodeURIComponent(actionId)}/demote`, { connection_id: connectionId, why, drill, by });
/** Cap an action on a connection at a level, or — with `null` — lift the cap. It only ever lowers. */
export const setActionCeiling = (actionId: string, connectionId: string, level: number | null, why = "", by?: string) =>
  send<Record<string, unknown>>(`/authority/${encodeURIComponent(actionId)}/ceiling`, { connection_id: connectionId, level, why, by });
/** Sign a standing grant for an action at L4: one target value, an expiry, a cap on uses. */
export const signStandingGrant = (actionId: string, connectionId: string, body: { target_value: string; expires_days: number; max_uses: number; by?: string }) =>
  send<{ grant: Record<string, unknown> }>(`/authority/${encodeURIComponent(actionId)}/widen`, { connection_id: connectionId, ...body });
export const graduateAction = (actionId: string, connectionId: string) =>
  send<Record<string, unknown>>(`/authority/${encodeURIComponent(actionId)}/graduate`, { connection_id: connectionId });
export const undoExecution = (actionId: string, entryId: string, connectionId: string) =>
  send<Record<string, unknown>>(
    `/authority/${encodeURIComponent(actionId)}/executions/${encodeURIComponent(entryId)}/undo`,
    { connection_id: connectionId });
export const getGatewayWrites = () =>
  read<{ writes: Record<string, unknown>[]; count: number; note: string }>("/authority/writes");

// ── the ledger API's read side (the developer screen) ────────────────────────────────────

export interface ContractDuty { duty: string; books: string[]; proposes: string[]; today: string; why: string }
export interface AgentContract {
  version: string;
  duties: ContractDuty[];
  [k: string]: unknown;
}
export interface EventKind {
  kind: string; what: string; payload: string[]; emitted_by: string; category: string; subscribable: boolean;
}
export interface ServicePrincipal {
  name: string; duties?: string[]; clearance?: string; created_at?: string; created_by?: string;
  revoked_at?: string;
  /** Arc ED, ED-2 — its grant: what narrows the agent policy for it. Absent or empty: not narrowed there. */
  areas?: string[]; entities?: string[]; actions?: string[]; connections?: string[];
  [k: string]: unknown;
}

/** Arc ED, ED-2 — the areas a principal's grant may name, as the API names them (`security/service_principals.AREAS`). */
export const PRINCIPAL_AREAS: { area: string; words: string }[] = [
  { area: "catalog:read", words: "Read the catalog, connections, metrics, findings and past runs" },
  { area: "catalog:read:org", words: "Read the catalog across the organisation within connection limits (requires catalog:read)" },
  { area: "objects:read", words: "Read objects and the ontology's contract" },
  { area: "actions:propose", words: "Propose a declared action for a person to approve" },
  { area: "analysis:run", words: "Ask questions and start analyses (spends model calls)" },
  { area: "automations:run", words: "Run an automation" },
  { area: "ledger:read", words: "Read the ledger's claims" },
  { area: "ledger:write", words: "Post a claim to the ledger" },
];

/** What a principal's grant holds it to, in words — "" when it names nothing (the agent policy alone holds it). */
export function grantWords(p: Pick<ServicePrincipal, "areas" | "entities" | "actions" | "connections">): string {
  const parts = [
    p.areas?.length ? `areas ${p.areas.join(", ")}` : "",
    p.entities?.length ? `entities ${p.entities.join(", ")}` : "",
    p.actions?.length ? `actions ${p.actions.join(", ")}` : "",
    p.connections?.length ? `connections ${p.connections.join(", ")}` : "",
  ].filter(Boolean);
  return parts.join(" · ");
}
export interface PrincipalRecord { principal: string; [k: string]: unknown }

export const getContract = () => read<AgentContract>("/ledger/v1/contract");
export const getEventCatalogue = () => read<{ kinds: EventKind[]; [k: string]: unknown }>("/ledger/v1/events/catalogue");
export const getServicePrincipals = () => read<{ principals: ServicePrincipal[] }>("/ledger/v1/principals/service");
export const getPrincipalRecord = (principal: string) =>
  read<PrincipalRecord>(`/ledger/v1/principals/${encodeURIComponent(principal)}/record`);
export const mintServicePrincipal = (body: Record<string, unknown>) =>
  send<Record<string, unknown>>("/ledger/v1/principals/service", body);
export const revokeServicePrincipal = (name: string, why: string) =>
  send<Record<string, unknown>>(`/ledger/v1/principals/service/${encodeURIComponent(name)}${qs({ why })}`, undefined, "DELETE");
/** A projection method registered from outside: it runs as a foreign tool and carries its backtest. */
export interface RegisteredMethod {
  name: string; kind: string; declared_by: string; tier: string; note: string; registered_at: string;
  backtest: { n: number; metric: string; mae: number | null; mape: number | null; coverage_stated: number | null;
    coverage_observed: number | null; measured_on: string[]; note: string };
  adapter: { kind: string; server_id: string; tool: string };
}

export interface MethodBody {
  name: string; kind: string; note?: string;
  backtest: { n: number; metric?: string; mae?: number | null; mape?: number | null; coverage_observed?: number | null; measured_on: string[] };
  adapter: { server_id: string; tool: string };
}

export const getMethods = () =>
  read<{ builtin: string[]; registered: RegisteredMethod[]; rule: string }>("/ledger/v1/methods");
export const registerMethod = (body: MethodBody) => send<RegisteredMethod>("/ledger/v1/methods", body);
export const withdrawMethod = (name: string) =>
  send<RegisteredMethod>(`/ledger/v1/methods/${encodeURIComponent(name)}`, undefined, "DELETE");

/** What the static gate says about a set of pack files — nothing is written by asking. */
export interface PackVerdict {
  ok: boolean; pack_id: string; errors: string[]; warnings: string[]; files: number;
  static_gate?: string; declares?: Record<string, number | boolean>;
}

export const checkPack = (files: Record<string, string>) => send<PackVerdict>("/packs/check", { files });
export const uploadPack = (files: Record<string, string>, overwrite = false) =>
  send<Record<string, unknown>>("/packs/upload", { files, overwrite });
export const getRestatements = (since: string, connectionId?: string) =>
  read<{ restatements: Record<string, unknown>[]; [k: string]: unknown }>(
    `/ledger/v1/restatements${qs({ since, connection_id: connectionId })}`);

// ── onboarding: coverage and the shopping list ───────────────────────────────────────────

export interface Onboarding {
  connection_id: string;
  hours: { hours: number | null; passed: boolean | null; note: string; gate_hours: number };
  packs: unknown[];
  shopping_list: { what?: string; unlocks?: string[]; [k: string]: unknown }[];
  shopping_note: string;
  coverage: Record<string, unknown>;
  [k: string]: unknown;
}

export const getOnboarding = (connectionId: string) =>
  read<Onboarding>(`/onboarding${qs({ connection_id: connectionId })}`);

// ── words for the ledger's own identifiers ───────────────────────────────────────────────

/** `user:ana` → `ana`; `person:ana` → `ana`; `monitor:churn-watch` → `the churn-watch monitor`;
 *  an empty author reads as nobody named, never as a blank cell. Given `me` (the reader, `useMe().actor`), the
 *  reader's own name reads as "you". */
export function whoLabel(who: string | null | undefined, me?: string | null): string {
  const w = (who ?? "").trim();
  if (!w) return "nobody named";
  const [kind, ...rest] = w.split(":");
  const name = rest.join(":");
  if (!name) {
    return w === "system" ? "the platform" : w === "person" ? "a person" : w === "unidentified" ? "nobody identified"
      : byWho(w, me);
  }
  if (kind === "user" || kind === "person") return byWho(name, me);
  // A monitor's id is a uuid, and the row beside it already names the metric.
  if (kind === "monitor") return /^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(name) ? "a monitor" : `the ${name} monitor`;
  if (kind === "process") return `the ${name.replace(/_/g, " ")} process`;
  if (kind === "agent") return `the ${name} agent`;
  if (kind === "claim") return "a restated claim";
  return `${kind} ${name}`;
}

/** A sentence the ledger wrote with a principal's id in it (`user:ana's assumption`) read with
 *  the name instead — the id is the ledger's, the name is the reader's. */
export function plainWho(text: string): string {
  return text.replace(/\b(?:user|person):([\w.-]+)/g, "$1");
}

export const VERDICT_WORDS: Record<string, string> = {
  answered: "answered",
  contradicted: "contradicted",
  no_data: "no data",
  no_definition: "no definition",
  withheld: "withheld",
  out_of_budget: "out of budget",
  tool_failed: "tool failed",
  as_expected: "as expected",
  better: "better than expected",
  worse: "worse than expected",
  missed: "moved outside its hold",
  cannot_tell: "cannot tell",
};

export const verdictWords = (v: string | null | undefined) => (v ? VERDICT_WORDS[v] ?? v.replace(/_/g, " ") : "");

// Mission history carries references and dispositions only. Open the source to read it.
export type MissionEvent = {
  kind: "mission" | "inquiry" | "run" | "decision" | "outcome";
  id: string; at: string; status: string; parent?: string; measured_for?: string;
  review?: string; label?: string;
};
export const missionHistory = (id: string) =>
  read<{ events: MissionEvent[]; limited: boolean }>(`/record/missions/${encodeURIComponent(id)}/history`, { cache: "no-store" });
export const linkMissionInquiry = (id: string, inquiry: string) =>
  send(`/record/missions/${encodeURIComponent(id)}/inquiries/${encodeURIComponent(inquiry)}`);

export type InstanceResult = { metric: string; value: number; unit: string };
export type ReaderCalculation = { value: number; unit: string; calculated_at: string };
export type PublishedMetric = {
  id: string; metric: string; label: string; published_at: string; publication_owner: string;
  calculation?: ReaderCalculation;
  original?: InstanceResult & { measured: string };
};
export type InstanceHistory = {
  instances: { id: string; name: string; revision: string }[];
  sessions: { id: string; instance: string; at: string; revision: string; result: InstanceResult | null }[];
  publications: PublishedMetric[];
  metrics: { id: string; label: string; revision: string }[];
  traces: boolean;
};

export function instanceClient(agent: string, connection: string) {
  const path = (part: string) => `/agents/custom/${encodeURIComponent(agent)}/${part}${qs({ connection_id: connection })}`;
  return {
    list: () => read<InstanceHistory>(path("instances"), { cache: "no-store" }),
    create: (name: string, revision: string) => send<{id: string}>(path("instances"), { name, revision }),
    run: (id: string, metric: string, revision: string, note: string) =>
      send(path(`instances/${encodeURIComponent(id)}/sessions`), { metric, revision, note }),
    transcript: (id: string) =>
      read<{steps: string[]}>(path(`sessions/${encodeURIComponent(id)}/transcript`), { cache: "no-store" }),
    publish: (id: string) => send(path(`sessions/${encodeURIComponent(id)}/publish`)),
    calculate: (id: string) => send<ReaderCalculation>(path(`publications/${encodeURIComponent(id)}/calculate`)),
  };
}

export const savePreference = (text: string, replaces: string) => send("/me/memories", { text, replaces });
export const expirePreference = (id: string) => send(`/me/memories/${encodeURIComponent(id)}/expire`);
export const searchPreferences = (about: string) =>
  send<{matches: {id: string; text: string}[]}>("/me/memories/reindex", { about });

export const missionReviews = () => read<{items: {id: string; name: string}[]; withheld: boolean}>(
  "/catalog/fabric", { cache: "no-store" });
export const runMissionReview = (id: string, review: string) =>
  send<{ id: string; run: string }>(`/record/missions/${encodeURIComponent(id)}/reviews/${encodeURIComponent(review)}`);
export const missionReviewStatus = (id: string) =>
  read<{ id: string; name: string; status: string; evidence: number; approval: number | null; rejection: number | null;
    timeline: { source?: { conn_id?: string } }[] }>(
    `/catalog/fabric/reviews/${encodeURIComponent(id)}`, { cache: "no-store" });

interface ReviewEntry { id: string; by: string; at: string; revision: number; ref: string }
export interface OutcomeComparison {
  question: string; decision: string; source: string; withheld: boolean;
  outcome: string; measured: string; result: string;
  actual: number | null; baseline: number | null; delta: number | null; booked_baseline: number | null;
  limits: (ReviewEntry & { direction: string; cost: number; seconds: number }) | null;
  usage: (ReviewEntry & { evidence: string; cost: number; seconds: number }) | null;
  checks: { metric: string; cost: string; service: string };
}
export type CollabAgent = { id: string; handle: string; name: string; purpose: string };
export interface RoomState {
  id: string; name: string; read_through?: string; saved?: string[]; following?: string[]; muted?: boolean;
  owner?: string; writable?: boolean; mode?: string; policy_id?: string;
}
export interface MissionChannel extends RoomState {
  agent?: CollabAgent;
  activity?: { id: string; flags: string[]; at: string; sender: string; text: string; replies: number; last: string; author: string }[];
  private?: boolean;
  team?: boolean;
  id: string; name: string; mission: string; title: string; members: string[]; connections: string[];
  reader: string; incoming: string; at: string; sender: string; preview: string;
}
// Bind the read to the workspace verified by Coworker's profile and connection picker.
// A second mount can run while the standalone shell is reinstalling the ambient header.
function channelRead<T>(path: string, workspace: string, signal: AbortSignal) {
  return read<T>(path, { cache: "no-store", signal, headers: { "X-Pramanyx-Workspace": workspace } });
}

export const missionChannels = (connection_id: string, workspace: string, signal: AbortSignal) =>
  channelRead<{ channels: MissionChannel[]; limited: boolean }>(
    `/record/mission-channels${qs({ connection_id })}`, workspace, signal);

export async function resumeSlack(token: string, workspace: string, signal: AbortSignal) {
  if (!/^[a-f0-9]{32}$/.test(token)) throw Error("Invalid Slack link");
  // Slack opens the URL and delivers the signed action independently.
  for (let i = 0; ; i++) {
    try {
      return await read<{connection:string; channel:string; root:string}>("/me/slack-continuations/" + token, {
        method:"POST", signal, cache:"no-store", headers:{"X-Pramanyx-Workspace":workspace},
      });
    } catch (error) {
      if (signal.aborted || !(error instanceof RecordError) || error.status !== 425 || i >= 12) throw error;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
  }
}

export type SelectedPoint = {source:string; row:number; column:number; baseline?:number | null};
export type PointAnalysisEvidence = {
  field:string; cells:{label:string;value:string}[]; change?:string; relative?:string;
  scope:string; at:string; receipt?:string; warnings:string[];
  revision?:number; versions?:Record<string, string | number>;
};
export type SharedAnalysis = { link: string } | { snapshot: {
  monitor?:{agent:string};
  revision?:number; versions?:Record<string,string|number>; period?:string[]; comparison?:string[];
  at:string; scope:string; warnings:string[]; figures:{label:string;value:string;note?:string}[];
  columns:string[]; rows:unknown[][];
} };
export type ShareReview = { preview:{text:string; channel:string; shared:SharedAnalysis}; digest:string };
export function shareAnalysis(conn:string, workspace:string, body:{
  agent:string; answer:string; audience:string; destination:string;
  note:string; mode:"link"|"snapshot"; confirm?:string;
}) {
  return read<ShareReview | {id:string}>("/me/collab-shares/" + encodeURIComponent(conn), {
    method:"POST", cache:"no-store", headers:{"Content-Type":"application/json","X-Pramanyx-Workspace":workspace},
    body:JSON.stringify(body),
  });
}

export interface MissionDiscussion {
  cursor?: string | null;
  reader: string;
  audience: string; mission: string; by: string; members: string[]; limited: boolean;
  channels: RoomState[];
  posts: (ReviewEntry & { channel?: string; sender: string; text: string; conversation?: string; reply_to?: string;
    grid?: { columns: string[]; rows: unknown[][]; row_count?: number } | null;
    answer_to?: string; warnings?: string[]; details?: string; sources?: string[];
    editable?: boolean; history?: string[]; edit_id?: string;
    slack_root?: boolean;
    watch_event?:number; watch_source?:string; watch_agent?:string;
    point?: SelectedPoint; evidence?: PointAnalysisEvidence; method?:"calculation"|"analysis"|"breakdown";
    shared?: SharedAnalysis; check?:"mix"|"coverage"; constraints?:string;
    origin?: {source:string; at:string; revision?:number; question:string; connection:string; schema:string;
      reads?:{metric:string;version?:number;run_id?:string;start:string;stop:string;grain:string;paths:string[]}[];
      filters?:Record<string,string>; period?:string[]; comparison?:string[];
      run?:string; figures:{label:string;value:string;note?:string}[]; versions?:Record<string, string | number>;
      chart?:{chart_type:string; chart_config?:Record<string, unknown>} | null; drill?:string; focus?:string;
      breakdown?:{label:string;value:string;previous:string;change:string}[]};
    addressed?: string; retry_id?: string;
    analysis_state?: "checking" | "interrupted" | "waiting" | "clarified" | "review" | "finished";
    needs_input?: boolean; clarification_for?: string; clarifies?: string;
    agent?: string; routed?: boolean; unverified?: boolean; models?: string[]; receipt?: string; failed?: boolean; target?: string; ask_connection?: string;
    pinned?: boolean; attachment?: { name: string; size: number }; reactions?: { emoji: string; count: number; mine: boolean }[] })[];
  comparisons: OutcomeComparison[];
}
const discussionPath = (id: string) => `/record/missions/${encodeURIComponent(id)}/discussion`;
export const missionDiscussion = (id: string, target?: string) =>
  read<MissionDiscussion>(discussionPath(id) + qs({ target }), { cache: "no-store" });
export const channelDiscussion = (id: string, workspace: string, signal: AbortSignal, target?: string) =>
  channelRead<Omit<MissionDiscussion, "comparisons">>(discussionPath(id) + qs({ compact: true, target }), workspace, signal);
const teamPath = (conn: string) => `/record/team-channels/${encodeURIComponent(conn)}`;
export const teamDiscussion = (conn: string, workspace: string, signal: AbortSignal, target?: string) =>
  channelRead<Omit<MissionDiscussion, "comparisons">>(teamPath(conn) + qs({ target }), workspace, signal);
const privatePath = (conn: string) => "/record/private-channels/" + encodeURIComponent(conn);
export const privateChannels = (conn: string, workspace: string, signal: AbortSignal) =>
  channelRead<{ people: { id: string; name: string }[]; channels: MissionChannel[] }>(privatePath(conn) + "?agents=true", workspace, signal);
export const activityChannels = (conn: string, workspace: string, signal: AbortSignal) =>
  channelRead<{ channels: MissionChannel[] }>(`/record/mission-channels${qs({ connection_id: conn, with_activity: true })}`, workspace, signal);
export const privateActivity = (conn: string, workspace: string, signal: AbortSignal) =>
  channelRead<{ channels: MissionChannel[] }>(privatePath(conn) + "?with_activity=true&agents=true", workspace, signal);
export const createPrivateChannel = (conn: string, members: string[], title?: string) =>
  send<{ id: string }>(privatePath(conn), { members, title });

function threadPath(id: string, team: boolean, privateConn?: string) {
  if (privateConn) return privatePath(privateConn) + "/" + encodeURIComponent(id);
  return team ? teamPath(id) : discussionPath(id);
}
export const privateDiscussion = (conn: string) => (id: string, workspace: string, signal: AbortSignal, target?: string) =>
  channelRead<Omit<MissionDiscussion, "comparisons">>(threadPath(id, false, conn) + qs({ target }), workspace, signal);
export const channelFile = (id: string, team: boolean, privateConn: string | undefined, post: string,
  workspace: string, signal: AbortSignal) =>
  channelRead<{name: string; data: string}>(threadPath(id, team, privateConn) + "/files/" + encodeURIComponent(post),
    workspace, signal);
export const channelChanges = (id: string, team: boolean, privateConn: string | undefined, cursor: string,
  workspace: string, signal: AbortSignal) =>
  channelRead<{ changed: boolean; offline?: boolean }>(
    threadPath(id, team, privateConn) + "/changes" + qs({ cursor }), workspace, signal);

export function collabHub<T>(conn:string, workspace:string, action:"manage"|"find", body:object, signal?:AbortSignal) {
  return read<T>("/record/collab/"+encodeURIComponent(conn)+"/"+action, {
    method:"POST",cache:"no-store",signal,headers:{"Content-Type":"application/json","X-Pramanyx-Workspace":workspace},
    body:JSON.stringify(body),
  });
}

export function watchThread<T>(conn:string,workspace:string,body:object) {
  return read<T>("/catalog/fabric/collab/"+encodeURIComponent(conn)+"/watch", {
    method:"POST",cache:"no-store",headers:{"Content-Type":"application/json","X-Pramanyx-Workspace":workspace},
    body:JSON.stringify(body),
  });
}

export function askCollab(conn: string, workspace: string, body: object) {
  return read<{saved: boolean}>("/record/collab/" + encodeURIComponent(conn) + "/ask", {
    method: "POST", headers: { "Content-Type": "application/json", "X-Pramanyx-Workspace": workspace },
    body: JSON.stringify(body),
  });
}

export async function postDiscussion(id: string, audience: string, data: object, team = false, privateConn?: string) {
  try {
    return await send(threadPath(id, team, privateConn), { ...data, audience });
  } catch (error) {
    if (error instanceof RecordError && error.status === 422 && "attachment" in data) {
      throw new RecordError(422, "Check the file name, format and size.");
    }
    // Union validation errors can echo the entire pasted URL and draft.
    if (error instanceof RecordError && error.status === 422 && "conversation" in data) {
      throw new RecordError(422, "Check the summary and use a direct Slack or Teams message link or GitHub issue or pull request link without extra parameters.");
    }
    throw error;
  }
}

interface PreferenceClaim {
  claim: string; topic: string; revision: string; conflict: boolean;
  sources: { id: string; at: string; text: string; value: string }[];
}
export const preferenceSummary = () => read<{ claims: PreferenceClaim[] }>("/me/memories/summary");
export const resolvePreference = (keep: string, revision: string) =>
  send("/me/memories/summary", { keep, revision });
