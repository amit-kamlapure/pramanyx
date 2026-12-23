// @vitest-environment jsdom
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { editorOf, measureNothing, writeIn } from "@/components/ui/richTextTesting";
import { readAreas } from "@/lib/areas";
import { readDiscoverSearch, type DiscoverItem } from "@/lib/discover";
import { savePage, type Page } from "@/lib/pages";
import { ExperienceContext, useExperience } from "@/lib/profiles";
import { change, fireEvent, optionsOf, render, screen, waitFor } from "@/lib/testing";
import { PageEditor, PageReader } from "./PageEditor";

vi.mock("@/lib/pages", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/pages")>(), savePage: vi.fn(),
}));
vi.mock("@/lib/areas", () => ({ readAreas: vi.fn() }));
vi.mock("@/lib/discover", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/discover")>(), readDiscoverSearch: vi.fn(),
}));

const page: Page = {
  id: "returns", kind: "page", title: "Returns", parent_id: "policies", domain: "sales", owner: "user:lee",
  synonyms: ["Refunds"], description: "How to count returns", body: "## Definition\n\nAn **order** sent back.",
  related: [{ kind: "table", id: "shop.orders" }], sources: ["https://example.org/policy"],
  state: "draft", revision: 3, updated_at: "2026-12-10T09:00:00Z",
};
const props = {
  connectionId: "shop", me: "user:sam", pages: [{ ...page, kind: "folder" as const, id: "policies", title: "Policies", parent_id: "" }],
  onSaved: vi.fn(), onCancel: vi.fn(),
};
const fill = (label: string, value: string) => change(screen.getByLabelText(label), { target: { value } });
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));

beforeAll(measureNothing);
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(readAreas).mockResolvedValue({
    areas: [{ id: "sales", name: "Sales", parent: "", source: "package", question: "", pack_id: "",
      business_owners: [], technical_owners: [] }],
    placed: { tables: {}, metrics: {}, connection: null },
  });
  vi.mocked(savePage).mockImplementation(async (_, draft) => ({ ...page, ...draft, revision: (draft.revision ?? 0) + 1 }));
});

it("waits for the domain label instead of flashing its internal key", async () => {
  render(<PageReader connectionId="shop" page={page} />);
  expect(screen.queryByText("sales")).toBeNull();
  expect(await screen.findByText("Sales")).toBeVisible();
  expect(screen.getByText("Domain").compareDocumentPosition(screen.getByText("Definition")) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
});

describe("PageEditor", () => {
  it("starts in the chosen folder with an empty body and saves formatted Markdown and pending entries", async () => {
    render(<PageEditor {...props} parentId="policies" />);
    const editor = await editorOf("Page body");
    expect(editor.getMarkdown().trim()).toBe("");
    expect(screen.getByRole("button", { name: "Publish" })).toBeDisabled();
    expect(screen.getByLabelText("Domain")).toHaveTextContent("Sales");
    expect(readAreas).toHaveBeenCalledWith("shop");
    fill("Title", "  Return rate  ");
    fill("Description", "Returned orders as a share of sales");
    fill("Synonyms", "Returns, Refund rate, returns");
    fireEvent.keyDown(screen.getByLabelText("Synonyms"), { key: "Enter" });
    click("Remove synonym Returns");
    fill("Synonyms", "Rate of returns");
    fill("Source", "https://example.org/sales?q=a,b");
    await writeIn("Page body", "## Definition\n\n**Returned** orders\n\n## Business use\n\nCheck quality.");
    click("Save as draft");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ revision: 1 })));
    expect(savePage).toHaveBeenCalledWith("shop", {
      kind: "page", title: "Return rate", description: "Returned orders as a share of sales", domain: "sales",
      owner: "user:sam", parent_id: "policies", synonyms: ["Refund rate", "Rate of returns"],
      sources: ["https://example.org/sales?q=a,b"], state: "draft", related: [],
      editor_doc: JSON.stringify(editor.getJSON()),
      body: expect.stringMatching(/^## Definition\s+\*\*Returned\*\* orders\s+## Business use\s+Check quality/),
    });
  });

  it("keeps edits and the original revision through a tree refresh and a failed publish", async () => {
    vi.mocked(savePage).mockRejectedValueOnce(new Error("Could not save changes."));
    const { rerender } = render(<PageEditor {...props} page={page} />);
    await editorOf("Page body");
    fill("Domain", "");
    fill("Owner", "user:amy");
    click("Remove asset shop.orders");
    click("Remove source https://example.org/policy");
    fill("Source", "Policy handbook");
    click("Add source");
    rerender(<PageEditor {...props} page={{ ...page, revision: 9 }} />);
    click("Publish");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not save changes.");
    expect(props.onSaved).not.toHaveBeenCalled();
    click("Publish");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledTimes(1));
    expect(savePage).toHaveBeenLastCalledWith("shop", expect.objectContaining({
      id: page.id, revision: 3, body: page.body, domain: "", owner: "user:amy",
      related: [], sources: ["Policy handbook"], state: "published",
    }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("offers only folders with full paths and saves the chosen destination on creation", async () => {
    const folder = props.pages[0];
    render(<PageEditor {...props} pages={[page, folder, { ...folder, id: "nested", title: "Orders", parent_id: folder.id },
      { ...folder, id: "top", title: "Orders" }]} />);
    await editorOf("Page body");
    expect(optionsOf(screen.getByLabelText("Folder"))).toEqual([
      { value: "", text: "All pages" }, { value: "top", text: "Orders" },
      { value: "policies", text: "Policies" }, { value: "nested", text: "Policies / Orders" },
    ]);
    fill("Folder", "nested");
    fill("Title", "Order history");
    click("Save as draft");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledOnce());
    expect(savePage).toHaveBeenCalledWith("shop", expect.objectContaining({ parent_id: "nested" }));
  });

  it("moves a draft to the root without submitting server metadata or its published copy", async () => {
    const published: Page = { ...page, revision: 2, title: "Old policy", state: "published" };
    render(<PageEditor {...props} page={{ ...page, published, can_edit: true }} />);
    await editorOf("Page body");
    expect(screen.getByLabelText("Folder")).toHaveTextContent("Policies");
    fill("Folder", "");
    click("Save as draft");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledOnce());
    const input = vi.mocked(savePage).mock.calls[0][1];
    expect(input).toMatchObject({ title: "Returns", parent_id: "", id: page.id, revision: 3, state: "draft" });
    expect(input).not.toHaveProperty("published");
    expect(input).not.toHaveProperty("updated_at");
    expect(input).not.toHaveProperty("can_edit");
  });

  it("scopes Discover, excludes other connections and already selected assets, and stores only kind and id", async () => {
    function WithDiscover() {
      const access = useExperience();
      return <ExperienceContext.Provider value={{ ...access, ready: true, allows: () => true }}>
        <PageEditor {...props} page={page} />
      </ExperienceContext.Provider>;
    }
    const table = (conn: string, name: string): DiscoverItem => ({
      kind: "table", id: conn + "." + name, name, connection_id: conn, connection_name: conn,
      href: "/?tab=catalog&conn=" + conn + "&table=" + name, line: "", area: "", area_how: "",
      owner: "", updated_at: "", state: "", certification: null, detail: {},
    });
    vi.mocked(readDiscoverSearch).mockResolvedValue({
      items: [table("other", "private"), table("shop", "orders"), table("shop", "shipments")],
      total: 3, by_meaning: false, withheld: {}, said: [],
    });
    render(<WithDiscover />);
    click("Add related asset");
    fill("Find a related asset", "ship");
    const choice = await screen.findByRole("button", { name: /shipments/ });
    expect(readDiscoverSearch).toHaveBeenCalledWith(expect.objectContaining({ connectionId: "shop", q: "ship" }));
    expect(screen.queryByText("private")).toBeNull();
    expect(screen.queryByText("orders")).toBeNull();
    fireEvent.click(choice);
    click("Publish");
    await waitFor(() => expect(props.onSaved).toHaveBeenCalledTimes(1));
    expect(savePage).toHaveBeenCalledWith("shop", expect.objectContaining({
      related: [...page.related, { kind: "table", id: "shop.shipments" }],
    }));
  });

  it("resets the editor when switching documents and cancels without saving", async () => {
    const { rerender } = render(<PageEditor {...props} page={page} />);
    await writeIn("Page body", "Unsaved content");
    rerender(<PageEditor {...props} page={{ ...page, id: "other", title: "Other", body: "Second page" }} />);
    expect((await editorOf("Page body")).getText()).toBe("Second page");
    click("Cancel");
    expect(props.onCancel).toHaveBeenCalledOnce();
    expect(savePage).not.toHaveBeenCalled();
  });
});

describe("PageReader", () => {
  it("renders the saved metadata, safe rich text and sources without executing markup or loading remote images", async () => {
    const { container } = render(<PageReader connectionId="shop" page={{
      ...page, state: "published", sources: [...page.sources, "javascript:alert(1)", "Team notes"],
      body: page.body + "\n\n[Manual](https://example.org) [bad](javascript:alert) ![remote](https://example.org/pixel)\n\n<script>evil()</script>",
    }} />);
    expect(await screen.findByText("Sales")).toBeInTheDocument();
    for (const text of ["Returns", "lee", "Refunds", page.description, "shop.orders", "Published", "Revision 3", "Team notes"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(container.querySelector("strong")).toHaveTextContent("order");
    expect(container.querySelector("script, img, [contenteditable]")).toBeNull();
    expect(screen.getAllByRole("link").map(a => a.getAttribute("href"))).toEqual(["https://example.org/", page.sources[0]]);
    expect(screen.getByRole("link", { name: "Manual" })).toHaveAttribute("rel", "noopener noreferrer");
  });
});

it("keeps selected text linked and supports leaving a table for a SQL example", async () => {
  render(<PageEditor {...props} />);
  const editor = await editorOf("Page body");
  await writeIn("Page body", "Orders");
  editor.commands.setTextSelection({from:1,to:7});
  click("Link");
  fill("The link's address", "https://example.org/orders");
  click("Add link");
  expect(editor.getMarkdown()).toContain("[Orders](https://example.org/orders)");
  editor.commands.enter();
  click("Table");
  click("2 columns × 2 rows");
  await screen.findByRole("group",{name:"Edit table"});
  click("+ Row");
  expect(editor.view.dom.querySelectorAll("tr")).toHaveLength(3);
  click("Continue below");
  expect(editor.isActive("table")).toBe(false);
  click("Code");
  click("Code block");
  expect(editor.isActive("codeBlock")).toBe(true);
  editor.commands.insertContent("SELECT count(*) FROM orders");
  expect(editor.getMarkdown()).toContain("```sql");
});

it("resolves old citation markers while editing without copying their names into the document", async () => {
  const token = "c".repeat(32);
  const original:Page = {...page, body:"See [Reference](/?tab=documents&cite="+token+") today.",
    related:[{kind:"metric",id:"orders",citation:token}],related_names:["Daily orders"],
    related_details:[{href:"/?tab=semantic&metric=orders"}]};
  const {unmount} = render(<PageEditor {...props} page={original}/>);
  const editor = await editorOf("Page body");
  await waitFor(()=>expect(editor.view.dom).toHaveTextContent("Daily orders"));
  expect(editor.view.dom).not.toHaveTextContent("Reference");
  editor.commands.insertContent("Next");
  click("Save as draft");
  await waitFor(()=>expect(savePage).toHaveBeenCalledOnce());
  const input = vi.mocked(savePage).mock.calls[0][1];
  expect(input.editor_doc).toContain(token);
  expect(input.editor_doc).not.toContain("Daily orders");
  expect(input.body).not.toContain("Daily orders");
  unmount();
  const {rerender}=render(<PageReader connectionId="shop" page={{...original,...input}}/>);
  expect(screen.getByTestId("page-document")).toHaveTextContent("Daily orders");
  rerender(<PageReader connectionId="shop" page={{...original,...input,related:[],related_details:[],related_names:[]}}/>);
  expect(screen.getByTestId("page-document")).toHaveTextContent("Unavailable asset");
  expect(screen.queryByText("Daily orders")).toBeNull();
});

it("can insert a matrix with header cells, callout, tasks and colored cells, then reopen it",async()=>{
  const {unmount}=render(<PageEditor {...props}/>);
  const editor=await editorOf("Page body");
  fill("Title","Weekly choices");
  click("Templates");
  click("Prioritization matrix");
  click("Use template");
  expect(editor.view.dom.querySelectorAll("th")).toHaveLength(7);
  click("Save as draft");
  await waitFor(()=>expect(savePage).toHaveBeenCalledOnce());
  const input = vi.mocked(savePage).mock.calls[0][1];
  const saved={...page,...input};
  unmount();
  const view=render(<PageReader connectionId="shop" page={saved}/>);
  expect(view.container.querySelectorAll("th")).toHaveLength(7);
  expect(view.container.querySelector("td[data-tone=green]")).toHaveTextContent("Do first");
  expect(view.container.querySelectorAll("[data-checked=false]")).toHaveLength(2);
  expect(view.container.querySelector("blockquote[data-tone=blue]")).toBeTruthy();
  view.unmount();
  render(<PageEditor {...props} page={saved}/>);
  const restored=await editorOf("Page body");
  expect(restored.view.dom.querySelectorAll("th")).toHaveLength(7);
  expect(restored.view.dom.querySelector("td[data-tone=green]")).toHaveTextContent("Do first");
});
