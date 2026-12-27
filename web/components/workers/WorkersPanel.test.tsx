// @vitest-environment jsdom
import { expect, it, vi } from "vitest";
import { change, fireEvent, render, screen, waitFor } from "@/lib/testing";
import WorkersPanel from "./WorkersPanel";
import { request } from "./workerClient";

vi.mock("@/lib/api", async original => ({
  ...await original<typeof import("@/lib/api")>(),
  getWorkspaces: async () => [{ id: "retail", name: "Retail" }],
  getConnections: async () => [{ name: "Sales", id: "crm", conn_type: "sqlite" }],
}));
vi.mock("./workerClient", async original => ({
  ...await original<typeof import("./workerClient")>(), request: vi.fn(),
}));

it("submits the read and USD limits, controls the displayed revision, and closes stopped sessions", async () => {
  const plan = "a".repeat(64);
  const posted: unknown[] = [];
  const states = ["Running", "Paused", "Manual", "Running", "Stopped"];
  vi.mocked(request).mockImplementation(async (url, body) => {
    if (body) {
      posted.push(body);
      return { id: "session" };
    }
    const revision = posted.length;
    const status = states[revision - 1];
    return {
      online: 2, workers: [], used: 0, hourly: 120, interval: 5, now: 100, unit_micros: 5000,
      plans: [{ id: plan, label: "Orders", version: 4, dataset: "sales" }],
      jobs: revision ? [{
        id: "session", revision, status, due: status === "Stopped" ? null : 110, worker: "first",
        created: 100, spec: posted[0], events: [], samples: [], charged: 3, attempt: 1,
        grant: { evidence: plan, recipient: "alice", reads: 0, read_limit: 2, spent_micros: 0, limit_micros: 12345 },
      }] : [],
    };
  });
  render(<WorkersPanel connections={[{ name: "Sales", id: "crm", conn_type: "sqlite" }]} connectionId="crm" onChange={vi.fn()} />);
  change(await screen.findByLabelText("Samples"), { target: { value: "3" } });
  change(screen.getByLabelText("Read limit"), { target: { value: "2" } });
  change(screen.getByLabelText("Spend limit (USD)"), { target: { value: "0.012345" } });
  fireEvent.click(screen.getByText("Queue job"));
  await screen.findByText(/Recipient alice/);
  expect(posted[0]).toMatchObject({ plan, samples: 3, read_limit: 2, limit_micros: 12345 });
  for (const [index, [label, command]] of [
    ["Pause", "pause"], ["Take over", "takeover"], ["Resume on another worker", "handoff"], ["Stop session", "stop"],
  ].entries()) {
    await waitFor(() => expect(screen.getByText("Session sessio · Revision " + (index + 1))).toBeVisible());
    fireEvent.click(screen.getByText(label));
    await waitFor(() => expect(posted[index + 1]).toEqual({ command, revision: index + 1 }));
  }
  await waitFor(() => expect(screen.queryByText("Stop session")).toBeNull());
  expect(screen.queryByText("Resume")).toBeNull();
  expect(screen.queryByText("Revoke grant")).toBeNull();
});

const common = {
  connections: [{ id: "crm", name: "Sales", conn_type: "sqlite" }], connectionId: "crm", onChange: vi.fn(),
};
const board = {
  online: 1, workers: [{ id: "one", seen: 100 }], plans: [], jobs: [], can_drain: true,
  local_workers: 1, used: 0, hourly: 80, interval: 5, now: 100, unit_micros: 0,
};

it("keeps maintenance out of schedules and gates processing on server authority", async () => {
  vi.mocked(request).mockReset().mockResolvedValue(board);
  const checks = render(<WorkersPanel {...common} view="checks" />);
  await screen.findByText("Run an approved metric");
  expect(screen.queryByText("Worker maintenance")).toBeNull();
  expect(screen.queryByText("Start local workers")).toBeNull();
  expect(screen.queryByText("Local load validation")).toBeNull();
  checks.unmount();
  const admin = render(<WorkersPanel {...common} view="processing" />);
  await screen.findByText("Worker maintenance");
  expect(screen.getByTestId("worker-status")).toHaveTextContent("Workers online");
  expect(screen.getByTestId("worker-status")).toHaveTextContent("0 of 80");
  expect(screen.getByText("Start local workers")).toBeVisible();
  expect(screen.queryByText("Queue job")).toBeNull();
  admin.unmount();
  vi.mocked(request).mockResolvedValue({ ...board, can_drain: false });
  render(<WorkersPanel {...common} view="processing" />);
  await screen.findByText("Deployment administrator access required.");
  expect(screen.queryByText("Start local workers")).toBeNull();
});

it("explains an unsupported selection without switching connections", () => {
  const onChange = vi.fn();
  render(<WorkersPanel view="processing" connectionId="unsupported" onChange={onChange}
    connections={[...common.connections, { id: "unsupported", name: "Warehouse", conn_type: "bigquery" }]} />);
  expect(screen.getByText("Warehouse does not support background processing.")).toBeVisible();
  expect(screen.getByRole("combobox", { name: "Connection" })).toBeEnabled();
  expect(onChange).not.toHaveBeenCalled();
});

it("never opens a different workflow when a linked check is missing or withheld", async () => {
  const api = vi.mocked(request).mockReset().mockResolvedValue({ ...board, jobs: [
    { id: "other", status: "Succeeded", spec: {}, created: 101, due: null },
    { id: "target", status: "Succeeded", spec: {}, created: 100, due: null, withheld: true },
  ] });
  render(<WorkersPanel {...common} view="workflows" jobId="target" />);
  await screen.findByText(/This check is unavailable/);
  expect(screen.queryByText("Queue job")).toBeNull();
  expect(api.mock.calls.some(([url]) => url.endsWith("/studio"))).toBe(false);
});
