// @vitest-environment jsdom
import { afterEach, beforeAll, expect, it, vi } from "vitest";

import { DomainCreator } from "@/components/ontology/DomainCreator";
import { measureNothing, writeIn } from "@/components/ui/richTextTesting";
import { change, fireEvent, screen, waitFor } from "@/lib/testing";
import { render } from "@/lib/testingProfile";

beforeAll(measureNothing);
afterEach(() => vi.unstubAllGlobals());

function panel({ conflict = false, failRead = false, parent = "orders" } = {}) {
  const writes: { path: string; method: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = String(url).replace(/^https?:\/\/[^/]+/, "").split("?")[0];
    if (path === "/people") return Response.json([]);
    if (init?.method && init.method !== "GET") {
      const body = JSON.parse(String(init.body));
      writes.push({ path, method: init.method, body });
      if (conflict) return Response.json({ detail: "This tag was just taken." }, { status: 409 });
      return Response.json({ id: body.id }, { status: 201 });
    }
    if (failRead) {
      failRead = false;
      return Response.json({ detail: "Domains unavailable" }, { status: 503 });
    }
    return Response.json({ areas: [{ id: "orders", name: "Orders" }] });
  }));
  const onCreated = vi.fn(), onCancel = vi.fn();
  render(<DomainCreator connectionId="demo shop" parent={parent} onCreated={onCreated} onCancel={onCancel} />);
  return { writes, onCreated, onCancel };
}

const create = () => screen.getByRole("button", { name: "Create" });
const enter = (label: string, value: string) => change(screen.getByLabelText(label), { target: { value } });

it("sends one new declaration with the selected parent, icon, Markdown and contacts", async () => {
  const { writes, onCreated } = panel();
  await waitFor(() => expect(screen.getByLabelText("Parent")).toHaveTextContent("Orders"));
  enter("Source", "support");
  enter("Display name", "Customer support");
  enter("Subtitle", "Who needs help?");
  await writeIn("Description", "Read **this**.");
  fireEvent.click(screen.getByRole("button", { name: "Icon: layers" }));
  fireEvent.click(await screen.findByRole("radio", { name: "phone" }));
  for (const [label, name] of [["Technical contacts", "ana"], ["Business contacts", "bo"]]) {
    enter(label, name);
    await screen.findByText(/Nobody by that name yet/);
    fireEvent.keyDown(screen.getByLabelText(label), { key: "Enter" });
  }
  fireEvent.click(create());
  await waitFor(() => expect(onCreated).toHaveBeenCalledWith("support"));
  expect(writes).toEqual([{ path: "/areas/demo%20shop", method: "POST", body: {
    id: "support", name: "Customer support", icon: "phone", question: "Who needs help?", parent: "orders",
    description: "Read **this**.", technical_owners: ["user:ana"], business_owners: ["user:bo"],
  } }]);
});

it("requires a unique identifier and a display name, and cancels without a write", async () => {
  const { writes, onCancel, onCreated } = panel();
  await waitFor(() => expect(screen.getByLabelText("Parent")).toBeEnabled());
  enter("Source", "support");
  expect(create()).toBeDisabled();
  enter("Display name", "Support");
  enter("Source", "Bad tag");
  expect(create()).toBeDisabled();
  enter("Source", "orders");
  expect(screen.getByText(/already in use/)).toBeVisible();
  expect(create()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(onCancel).toHaveBeenCalledOnce();
  expect(onCreated).not.toHaveBeenCalled();
  expect(writes).toEqual([]);
});

it("keeps the draft after a conflict and allows changing the suggested identifier", async () => {
  const { writes, onCreated } = panel({ conflict: true, parent: "" });
  enter("Display name", "Customer support");
  await waitFor(() => expect(create()).toBeEnabled());
  enter("Parent", "orders");
  fireEvent.click(create());
  expect(await screen.findByRole("alert")).toHaveTextContent("This tag was just taken.");
  expect(writes[0].body).toMatchObject({ id: "customer_support", parent: "orders" });
  expect(onCreated).not.toHaveBeenCalled();
  enter("Source", "customer_care");
  expect(screen.getByLabelText("Display name")).toHaveValue("Customer support");
  expect(create()).toBeEnabled();
});

it("retries a failed read and never silently drops a missing parent", async () => {
  const { writes } = panel({ failRead: true, parent: "gone" });
  enter("Display name", "Support");
  expect(await screen.findByRole("alert")).toHaveTextContent("Domains unavailable");
  expect(create()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText(/Choose a parent available/);
  expect(create()).toBeDisabled();
  enter("Parent", "");
  expect(create()).toBeEnabled();
  expect(writes).toHaveLength(0);
});
