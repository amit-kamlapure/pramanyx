// @vitest-environment jsdom
import { expect, it, vi } from "vitest";
import { change, fireEvent, render, screen } from "@/lib/testing";
import { request } from "./workerClient";
import { WorkflowStudio } from "./WorkflowStudio";

vi.mock("./workerClient", () => ({ request: vi.fn() }));

const base = {
  number: 1, goal: "Flag any above 50", author: "Coworker", agent: "coworker", model: "test/model",
  method: "maximum", direction: "above", limit: "50", test: { value: "80", flagged: true }, activated: true,
};
const candidate = {
  ...base, number: 2, based_on: 1, goal: "Raise to 90", limit: "90",
  test: { value: "80", flagged: false }, activated: false,
};
const state = {
  revision: 4, active: 1, source: "saved", values: ["60", "80"], label: "Orders", authors: [],
  model: "test/model", versions: [base, candidate], events: [], runs: [{ id: "run", version: 1, value: "80" }],
};
const evaluation = {
  id: "comparison", by: "alice", active: 1, previous: 0, correct: 2, passed: true, reason: "",
  cases: state.values.map(() => ({ prior: true, candidate: false, expected: false, active: true })),
};

it("keeps the tested agent and revision when requesting a proposal", async () => {
  const agent = { id: "orders", name: "Order review", revision: "0123456789ab" };
  const original = { ...base, agent: agent.id, agent_revision: agent.revision, author: agent.name };
  const api = vi.mocked(request).mockReset()
    .mockResolvedValueOnce({ ...state, versions: [original], authors: [agent] })
    .mockResolvedValueOnce({ ...state, versions: [original,
      { ...candidate, agent: agent.id, agent_revision: agent.revision, author: agent.name }], authors: [agent] });
  render(<WorkflowStudio url="/studio" connection="orders" />);
  fireEvent.click(screen.getByText("Open workflow studio"));
  fireEvent.click(await screen.findByText("Improve v1"));
  expect(screen.getByLabelText("Workflow author")).toBeDisabled();
  change(screen.getByLabelText("Workflow goal"), { target: { value: "Raise to 90" } });
  fireEvent.click(screen.getByText("Propose and test"));
  await screen.findByText("Evaluate v2");
  expect(api).toHaveBeenLastCalledWith("/studio", {
    action: "improve", revision: 4, version: 1, goal: "Raise to 90",
    author: agent.id, agent_revision: agent.revision, model: "test/model",
  });
});

it("waits for human labels and approves exactly the passing comparison, keeping the checkpoint pinned", async () => {
  const api = vi.mocked(request).mockReset();
  api.mockResolvedValueOnce(state)
    .mockResolvedValueOnce({ ...state, revision: 5, versions: [base, { ...candidate, evaluation }] })
    .mockResolvedValueOnce({ ...state, revision: 6, active: 2, versions: [base, { ...candidate, activated: true }] });
  render(<WorkflowStudio url="/studio" connection="orders" />);
  fireEvent.click(screen.getByText("Open workflow studio"));
  const evaluate = await screen.findByText("Evaluate v2");
  expect(screen.queryByText("Activate v2")).toBeNull();
  expect(screen.queryByText(/Approve and activate/)).toBeNull();
  for (const n of [1, 2]) {
    expect(evaluate).toBeDisabled();
    change(screen.getByLabelText(`Expected verdict after sample ${n} for v2`), { target: { value: "pass" } });
  }
  fireEvent.click(evaluate);
  const approve = await screen.findByText("Approve and activate v2");
  expect(api).toHaveBeenLastCalledWith("/studio", { action: "evaluate", version: 2, revision: 4, expected: [false, false] });
  expect(screen.getByRole("status")).toHaveTextContent("Matched 0/2 → 2/2");
  expect(screen.getByText(/Active revision 1/)).toBeVisible();
  fireEvent.click(approve);
  await screen.findByText(/Active revision 2/);
  expect(api).toHaveBeenLastCalledWith("/studio", { action: "promote", version: 2, revision: 5, token: "comparison" });
  expect(screen.getByText(/Pinned v1/)).toBeVisible();
  expect(screen.getByText("Roll back to v1")).toBeEnabled();
});

it("shows a failed evaluation and lets the reviewer reject without switching versions", async () => {
  const failed = { ...evaluation, passed: false, correct: 1, reason: "Missed a verdict." };
  const api = vi.mocked(request).mockReset()
    .mockResolvedValueOnce({ ...state, versions: [base, { ...candidate, evaluation: failed }] })
    .mockResolvedValueOnce({ ...state, versions: [base, { ...candidate, rejected: true }] });
  render(<WorkflowStudio url="/studio" connection="orders" />);
  fireEvent.click(screen.getByText("Open workflow studio"));
  await screen.findByText(/Missed a verdict/);
  expect(screen.queryByText(/Approve and activate/)).toBeNull();
  fireEvent.click(screen.getByText("Reject v2"));
  await screen.findByText(/v2 · Rejected/);
  expect(api).toHaveBeenLastCalledWith("/studio", { action: "reject", version: 2, revision: 4 });
  expect(screen.getByText(/Active revision 1/)).toBeVisible();
});

it("reserves the final observation and requests a proposal without activation", async () => {
  const local = { ...base, agent: undefined, author: "Local rule planner" };
  const active = { ...state, values: ["60", "80", "65"], versions: [local] };
  const api = vi.mocked(request).mockReset().mockResolvedValue(active);
  render(<WorkflowStudio url="/studio" connection="orders" />);
  fireEvent.click(screen.getByText("Open workflow studio"));
  fireEvent.click(await screen.findByText("Find a better rule for v1"));
  const submit = screen.getByText("Find and test a rule");
  expect(submit).toBeDisabled();
  expect(screen.getByText(/65 · Final check/)).toBeVisible();
  ["pass", "flag", "pass"].forEach((value, i) =>
    change(screen.getByLabelText(`Expected verdict after sample ${i + 1} for v1`), { target: { value } }));
  fireEvent.click(submit);
  expect(api).toHaveBeenLastCalledWith("/studio", {
    action: "optimize", revision: 4, version: 1, expected: [false, true, false],
  });
});

it("shows training scores separately and protects the automatic final check", async () => {
  const automatic = { ...candidate, automatic: true, training_scores: { last: 2, minimum: 1 },
    evaluation: { ...evaluation, cases: [...evaluation.cases, evaluation.cases[1]] } };
  vi.mocked(request).mockReset().mockResolvedValue({ ...state, values: ["60", "80", "65"], versions: [base, automatic] });
  render(<WorkflowStudio url="/studio" connection="orders" />);
  fireEvent.click(screen.getByText("Open workflow studio"));
  expect(await screen.findByText(/last 2\/2 · minimum 1\/2/)).toBeVisible();
  expect(screen.queryByText("Test v2")).toBeNull();
  expect(screen.queryByText("Improve v2")).toBeNull();
  expect(screen.getByText("Approve and activate v2")).toBeEnabled();
});
