// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProductionControls } from "./ProductionControls";

afterEach(() => vi.unstubAllGlobals());

async function controls(mine: boolean, approved = false, declined = false) {
  const submit = vi.fn();
  const review = {
    id: "proposal", requester: "user:maker", mine, approved, declined,
    action: "Roll back", can_review: !mine && !approved && !declined, expires: 1900000000,
    from_version: "2", to_version: "1", from_checkpoint: "from", to_checkpoint: "to", gate: {},
  };
  const deployment = {
    workspace: "Pilot", workspace_id: "pilot", stamp: "stamp", trained: true, connections: 1,
    review, events: [], rollback: true, options: [],
  };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ live: "version", deployment })));
  render(<ProductionControls url="/evals" agent="" busy={false} reports={[]} describe={String} submit={submit} />);
  await screen.findByRole("region", { name: "ML release review" });
  return submit;
}

it.each([true, false])("lets a reviewer decide without the requester's private replay (approve %s)", async approve => {
  const submit = await controls(false);
  expect(screen.queryByRole("button", { name: "Roll back" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: approve ? "Approve rollback" : "Decline" }));
  expect(submit).toHaveBeenCalledWith("/model-review", {
    workspace_id: "pilot", stamp: "stamp", confirmed: true, request_id: "proposal", approve,
  }, undefined);
});

it("keeps the requester out of approval and blocks a pending rollback", async () => {
  await controls(true);
  expect(screen.getByText("Awaiting ML review")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Approve rollback|Roll back/ })).toBeNull();
});

it.each([true, false])("binds the confirmation only to an approved request (approved %s)", async approved => {
  const submit = await controls(true, approved, !approved);
  expect(screen.getByText(approved ? "Approved" : "Declined")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Roll back" }));
  expect(submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: approved ? "Confirm rollback" : "Request ML review" }));
  expect(submit).toHaveBeenCalledWith("/rollback", {
    workspace_id: "pilot", stamp: "stamp", confirmed: true, ...(approved ? { review_id: "proposal" } : {}),
  }, undefined);
});

it("lets the requester cancel a stale approval without applying it", async () => {
  const submit = await controls(true, true);
  fireEvent.click(screen.getByRole("button", { name: "Cancel release request" }));
  expect(submit).toHaveBeenCalledWith("/model-review", {
    workspace_id: "pilot", stamp: "stamp", confirmed: true, request_id: "proposal", approve: false, cancel: true,
  }, undefined);
});
