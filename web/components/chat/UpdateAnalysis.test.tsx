// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@/lib/testing";
import { expect, it, vi } from "vitest";
import type { ScopeCommand, ScopeUpdate } from "@/lib/api";
import { UpdateAnalysis } from "./UpdateAnalysis";

const open: ScopeUpdate = { state: "open", metric: "Orders", revision: 1, dimensions: ["region"],
  periods: ["2026-12-07","2026-12-13","2026-12-14","2026-12-20"] };

it("queues once and withdraws using the same id and the latest server revision", async () => {
  const commands: ScopeCommand[] = [];
  let current = open;
  const request = async (_: string, cmd?: ScopeCommand) => {
    if (cmd) {
      commands.push(cmd);
      current = {...current, command: cmd.command, value: cmd.value, revision: current.revision + 1,
        state: cmd.action === "exclude" ? "queued" : "withdrawn"};
    }
    return current;
  };
  render(<UpdateAnalysis run="test" closed={false} request={request} followUp={vi.fn()} />);
  fireEvent.click(await screen.findByText("Update this analysis"));
  fireEvent.change(screen.getByLabelText("Value to exclude"), {target:{value:"West"}});
  fireEvent.click(screen.getByText("Update both periods"));
  fireEvent.click(await screen.findByText("Withdraw"));
  expect(await screen.findByText(/Withdrawn/)).toBeVisible();
  expect(commands).toEqual([{action:"exclude", dimension:"region", value:"West", command:expect.any(String), revision:1},
    {action:"withdraw", command:commands[0].command, revision:2}]);
});

it("never auto-sends a draft after the run wins the race", async () => {
  const followUp = vi.fn();
  const request = vi.fn(async (): Promise<ScopeUpdate> => open);
  const props = {run:"late", request, followUp};
  const {rerender} = render(<UpdateAnalysis {...props} closed={false}/>);
  fireEvent.click(await screen.findByText("Update this analysis"));
  fireEvent.change(screen.getByLabelText("Value to exclude"), {target:{value:"West"}});
  request.mockResolvedValue({...open, state:"closed", revision:2});
  rerender(<UpdateAnalysis {...props} closed/>);
  await waitFor(() => expect(screen.getByText("Ask as a follow-up")).toBeVisible());
  expect(followUp).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Ask as a follow-up"));
  expect(followUp).toHaveBeenCalledExactlyOnceWith("Exclude West from region in both periods.");
});

it("defers sharing until a verified answer and only inspects it", async () => {
  const api = await import("@/lib/api");
  const inspect = vi.spyOn(api, "reviewComparison").mockResolvedValue({channels: []});
  try {
    const request = vi.fn(async () => open);
    const props = {run:"comparison", request, followUp:vi.fn()};
    const {rerender} = render(<UpdateAnalysis {...props} closed={false}/>);
    fireEvent.click(await screen.findByText("Update this analysis"));
    fireEvent.change(screen.getByLabelText("Value to exclude"), {target:{value:"Send this to the team"}});
    fireEvent.click(screen.getByText("Review when complete"));
    expect(inspect).not.toHaveBeenCalled();
    rerender(<UpdateAnalysis {...props} closed reviewable/>);
    expect(await screen.findByText("Review a Collab snapshot")).toBeVisible();
    expect(inspect).toHaveBeenCalledExactlyOnceWith("comparison","inspect","",undefined);
    expect(props.followUp).not.toHaveBeenCalled();
  } finally { inspect.mockRestore(); }
});
