// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { WorkspaceReaders } from "@/components/WorkspaceReaders";
import { WorkspaceSwitcher } from "@/components/WorkspaceSwitcher";

const me = vi.hoisted(() => ({ signed_in: true, permissions: ["admin.manage_org"] }));
vi.mock("@/lib/useMe", () => ({ useMe: () => me }));
vi.mock("@/lib/config", () => ({ getApiBase: () => "/api" }));

const target = { principal: "user:alex@example.test", label: "Alex" };
const group = { principal: "group:sales", label: "Sales team" };
const service = { principal: "service:daily-report", label: "daily-report" };
const options = [target, group, service];
const empty = { readers: [], options };
const record = { ...target, id: "grant-17" };
const full = { readers: [record], options };
const path = "/api/workspaces/ws2/readers";
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));
const find = (name: string) => screen.findByRole("button", { name });

function settings() {
  const ws = (id: string, name: string) => ({
    id, name, description: "", connection_ids: [], is_default: false, created_at: "", updated_at: "",
  });
  render(<WorkspaceSwitcher workspaces={[ws("ws1", "Main"), ws("ws2", "Sales")]} selectedWorkspace="ws1"
    loadOptions={async () => []} onWorkspaceChange={vi.fn()} onCreateWorkspace={vi.fn()}
    onUpdateWorkspace={vi.fn()} onDeleteWorkspace={vi.fn()} />);
}

afterEach(() => {
  vi.unstubAllGlobals();
  me.permissions = ["admin.manage_org"];
  me.signed_in = true;
});

describe("workspace catalog readers", () => {
  it("loads only for the managed workspace and sends only a selected identity or an exact grant ID", async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json(empty))
      .mockResolvedValueOnce(Response.json(record))
      .mockResolvedValueOnce(Response.json(full))
      .mockResolvedValueOnce(Response.json({ removed: true }))
      .mockResolvedValueOnce(Response.json(empty));
    vi.stubGlobal("fetch", request);
    settings();
    await click("Switch workspace");
    await click("Manage Sales");
    expect(request).not.toHaveBeenCalled();
    await click("Catalog readers");
    await find("Add service:daily-report");
    expect(request).toHaveBeenCalledWith(path, expect.objectContaining({ cache: "no-store" }));
    const search = screen.getByLabelText("Find a catalog reader");
    await userEvent.type(search, "Sales team");
    expect(screen.queryByText("Alex")).toBeNull();
    expect(await find("Add group:sales")).toBeVisible();
    await userEvent.clear(search);
    await click("Add " + target.principal);
    expect(request).toHaveBeenNthCalledWith(2, path, expect.objectContaining({
      method: "POST", body: JSON.stringify({ principal: target.principal }),
    }));
    await find("Remove " + target.principal);
    expect(screen.queryByRole("button", { name: "Add " + target.principal })).toBeNull();
    await click("Remove " + target.principal);
    await click("Cancel");
    expect(request).toHaveBeenCalledTimes(3);
    await click("Remove " + target.principal);
    await click("Confirm removal of " + target.principal);
    expect(await screen.findByText("No direct grants.")).toBeVisible();
    expect(request).toHaveBeenNthCalledWith(4, path + "/grant-17", { method: "DELETE" });
    expect(request).toHaveBeenCalledTimes(5);
  });

  it("keeps the roster hidden for local operators and non-admins", async () => {
    const request = vi.fn();
    vi.stubGlobal("fetch", request);
    me.signed_in = false;
    settings();
    await click("Switch workspace");
    await click("Manage Sales");
    expect(screen.queryByText("Catalog readers")).toBeNull();
    await click("Back");
    me.signed_in = true;
    me.permissions = ["resource.write"];
    await click("Switch workspace");
    await click("Switch workspace");
    expect(screen.queryByRole("button", { name: "Manage Sales" })).toBeNull();
    expect(request).not.toHaveBeenCalled();
  });

  it("drops stale identities on a failed write and refreshes from the server", async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json(empty))
      .mockResolvedValueOnce(new Response("private diagnostics", { status: 409 }))
      .mockResolvedValueOnce(Response.json({ readers: [
        { id: "stale", principal: null, label: "Unavailable service" },
      ], options: [] }));
    vi.stubGlobal("fetch", request);
    render(<WorkspaceReaders workspaceId="ws2" />);
    await click("Catalog readers");
    await find("Add service:daily-report");
    await click("Add service:daily-report");
    expect(await screen.findByRole("alert")).toHaveTextContent("Refresh");
    expect(screen.queryByText("private diagnostics")).toBeNull();
    expect(screen.queryByText("Alex")).toBeNull();
    await click("Refresh");
    expect(await find("Remove stale")).toBeVisible();
    expect(screen.getByText("No matching readers to add.")).toBeVisible();
  });

  it("aborts the previous workspace read and never treats an unavailable roster as empty", async () => {
    const request = vi.fn().mockImplementationOnce(() => new Promise(() => {}))
      .mockResolvedValueOnce(new Response(null, { status: 403 }));
    vi.stubGlobal("fetch", request);
    const view = render(<WorkspaceReaders workspaceId="ws1" />);
    await click("Catalog readers");
    await waitFor(() => expect(request).toHaveBeenCalledOnce());
    view.rerender(<WorkspaceReaders workspaceId="ws2" />);
    expect(request.mock.calls[0][1].signal.aborted).toBe(true);
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn’t load");
    expect(screen.queryByText("No direct grants.")).toBeNull();
  });
});
