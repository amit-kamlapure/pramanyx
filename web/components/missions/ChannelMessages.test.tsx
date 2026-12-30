// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@/lib/testing";
import { ChannelMessages, position, type Post } from "./ChannelMessages";

const root: Post = { id: "one", sender: "user:sam", by: "user:sam", ref: "m1", revision: 2,
  at: "2026-12-10T10:00:00Z", text: "Dispatch update" };
const response: Post = { ...root, id: "two", reply_to: root.id, text: "Check @Ana, late orders [42]." };
const props = { posts: [root, response], reader: "scope", channel: "ops", by: "user:ana",
  limited: false, mark: vi.fn(() => true) };
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const search = (value: string) => fireEvent.change(screen.getByLabelText("Search messages"), { target: { value } });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  localStorage.clear();
  window.history.replaceState(null, "", "/");
});

it("searches full replies, highlights literal terms and jumps into the original thread", () => {
  const reply = vi.fn();
  const scroll = vi.spyOn(Element.prototype, "scrollIntoView");
  render(<ChannelMessages {...props} reply={reply} limited />);
  search('from:sam [42] "LATE orders"');
  expect(screen.getByRole("status")).toHaveTextContent("1 result in available records");
  expect(screen.getByText("[42]").tagName).toBe("MARK");
  expect(screen.getByText("late orders").tagName).toBe("MARK");
  expect(screen.queryByText(root.text)).toBeNull();
  fireEvent.click(button("Jump to message"));
  expect(screen.getByLabelText("Search messages")).toHaveValue("");
  expect(screen.getByTestId("channel-thread")).toHaveTextContent(root.text);
  expect(document.activeElement).toHaveTextContent(response.text);
  expect(document.activeElement).not.toHaveTextContent(root.text);
  expect(scroll).toHaveBeenCalledWith({ block: "center" });
  fireEvent.click(button("Reply in thread (1)"));
  expect(reply).toHaveBeenCalledWith(root);
});

it("combines mentions with search and updates results on live delivery without matching code, email or longer names", () => {
  const posts = [root, response, { ...root, id: "three", text: "hi@ana @anabel `@ana` https://test.example/@ana" }];
  const { rerender } = render(<ChannelMessages {...props} posts={posts} />);
  expect(screen.getByText("@Ana")).toBeVisible();
  fireEvent.click(button(/Mentions/));
  expect(screen.getAllByTestId("channel-thread")).toHaveLength(1);
  search("from:me ship");
  expect(screen.getByRole("status")).toHaveTextContent("No matches");
  const next = { ...root, id: "four", sender: props.by, by: props.by, text: "ship @user:ana." };
  rerender(<ChannelMessages {...props} posts={[...posts, next]} />);
  expect(screen.getByRole("status")).toHaveTextContent("1 result");
  fireEvent.keyDown(screen.getByLabelText("Search messages"), { key: "Enter" });
  expect(document.activeElement).toHaveTextContent(next.text);
  expect(button(/Mentions/)).toHaveAttribute("aria-pressed", "false");
});

it("stores only IDs per reader and channel, restores saves, and removes them from results", () => {
  const { rerender } = render(<ChannelMessages {...props} />);
  fireEvent.click(screen.getAllByRole("button", { name: "Save message" })[1]);
  expect(localStorage.length).toBe(1);
  expect(JSON.parse(localStorage.getItem(localStorage.key(0)!)!)).toEqual([response.id]);
  for (const overrides of [{ reader: "different" }, { channel: "elsewhere" }]) {
    rerender(<ChannelMessages {...props} {...overrides} />);
    fireEvent.click(button("Saved"));
    expect(screen.getByRole("status")).toHaveTextContent("No matches");
  }
  rerender(<ChannelMessages {...props} />);
  fireEvent.click(button("Saved"));
  expect(screen.getByTestId("channel-thread")).toHaveTextContent(response.text);
  fireEvent.click(button("Remove from saved"));
  expect(screen.queryByTestId("channel-thread")).toBeNull();
  expect(localStorage.length).toBe(0);
});

it("reports a failed save without claiming success", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw Error("Full"); });
  render(<ChannelMessages {...props} posts={[root]} />);
  fireEvent.click(button("Save message"));
  expect(screen.getByRole("alert")).toHaveTextContent("saved messages");
  expect(button("Save message")).toHaveAttribute("aria-pressed", "false");
});

it("renders code, web links and exact email mentions safely without interpreting raw HTML", () => {
  const text = "**Ready** **@ana@example.org**. <img src=x> (https://example.org/check). javascript:alert(1) " +
    "`a < b`\n```\nhttps://example.org/code\n@other\n```";
  const { container } = render(<ChannelMessages {...props} by="user:ana@example.org" posts={[
    { ...root, revision: 0, text, conversation: "javascript:alert(1)" },
  ]} />);
  expect(screen.getByText("Ready").tagName).toBe("STRONG");
  expect(screen.getByText("a < b").tagName).toBe("CODE");
  expect(container.querySelector("pre code")?.textContent).toBe("https://example.org/code\n@other");
  expect(container.querySelector("img")).toBeNull();
  const link = screen.getByRole("link");
  expect(link).toHaveAttribute("href", "https://example.org/check");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  fireEvent.click(button(/Mentions/));
  expect(screen.getByText("@ana@example.org")).toBeVisible();
});

it("offers exactly the supported reactions and delegates toggles on replies, keeping counts in read-only mode", async () => {
  const onReact = vi.fn();
  const posts = [root, { ...response, reactions: [{ emoji: "👍", count: 3, mine: true }] }];
  const { rerender } = render(<ChannelMessages {...props} posts={posts} onReact={onReact} />);
  expect(button("👍 3")).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(button("👍 3"));
  expect(onReact).toHaveBeenCalledWith("two", "👍");
  fireEvent.click(screen.getAllByRole("button", { name: "Add reaction" })[1]);
  const picker = within(await screen.findByRole("dialog", { name: "Reactions" }));
  expect(picker.getAllByRole("button").map(b => b.textContent)).toEqual(["👍", "❤️", "🎉", "👀", "✅", "🙏", "😂", "🚀"]);
  fireEvent.click(picker.getByRole("button", { name: "❤️" }));
  expect(onReact).toHaveBeenLastCalledWith("two", "❤️");
  rerender(<ChannelMessages {...props} posts={posts} />);
  expect(screen.queryByRole("button", { name: "Add reaction" })).toBeNull();
  expect(button("👍 3")).toBeDisabled();
});

it("finds attachment names and hands the original post to the download handler", () => {
  const post = { ...response, text: "Q3 report.pdf", attachment: { name: "Q3 report.pdf", size: 2048 } };
  const onDownload = vi.fn();
  const posts = [root, post];
  const { rerender } = render(<ChannelMessages {...props} posts={posts} onDownload={onDownload} />);
  expect(screen.getByText(post.text)).toBeVisible();
  expect(screen.getByText("2.0 KB")).toBeVisible();
  search("report.pdf");
  fireEvent.click(button("Download Q3 report.pdf"));
  expect(onDownload.mock.calls[0][0]).toBe(post);
  rerender(<ChannelMessages {...props} posts={posts} />);
  expect(button("Download Q3 report.pdf")).toBeDisabled();
});

it("copies a minimal Coworker URL and restores focus on the linked reply after reload", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", Object.assign(Object.create(window.navigator), { clipboard: { writeText } }));
  window.history.replaceState(null, "", "/coworker?conn=shops&token=secret&view=channels#private");
  const first = render(<ChannelMessages {...props} />);
  fireEvent.click(screen.getAllByRole("button", { name: "Copy message link" })[1]);
  await screen.findByText("Link copied");
  const url = writeText.mock.calls[0][0];
  expect(url).toBe(location.origin + "/coworker?view=channels&conn=shops&missionChannel=ops&missionMessage=ops.two");
  first.unmount();
  window.history.replaceState(null, "", url);
  const { rerender } = render(<ChannelMessages {...props} />);
  expect(document.activeElement).toHaveTextContent(response.text);
  rerender(<ChannelMessages {...props} posts={[root]} />);
  expect(screen.getByRole("status")).toHaveTextContent("outside available records");
});

it("offers a minimal manual link when the clipboard is unavailable and keeps orphan replies visible", async () => {
  vi.stubGlobal("navigator", Object.assign(Object.create(window.navigator), { clipboard: undefined }));
  window.history.replaceState(null, "", "/?tab=missions&token=secret");
  render(<ChannelMessages {...props} posts={[response]} reply={vi.fn()} />);
  expect(screen.getByText("Original message outside available records.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Reply" })).toBeNull();
  fireEvent.click(button("Copy message link"));
  expect(await screen.findByRole("link", { name: "Message link" })).toHaveAttribute("href",
    location.origin + "/?tab=missions&id=m1&missionChannel=ops&missionMessage=ops.two");
});

it("observes the newest incoming message only in context and preserves manual read marking", () => {
  const observe = vi.fn(), disconnect = vi.fn();
  let visible!: () => void;
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
      visible = () => callback([{ isIntersecting: true }]);
    }
    observe = observe;
    disconnect = disconnect;
  });
  render(<ChannelMessages {...props} />);
  expect(observe.mock.calls[0][0]).toHaveTextContent(response.text);
  search("late");
  expect(disconnect).toHaveBeenCalledOnce();
  expect(props.mark).not.toHaveBeenCalled();
  fireEvent.click(button("Clear filters"));
  act(() => visible());
  expect(props.mark).toHaveBeenCalledWith(props.reader, props.channel, position(response));
  fireEvent.click(button("Mark channel read"));
  expect(props.mark).toHaveBeenCalledTimes(2);
});

it("saves, follows and edits by id, preserving previous versions and reader position", async () => {
  const manage=vi.fn(async (_change:object)=>true);
  const post={...root,editable:true,edit_id:"v1",history:["Initial"],by:props.by,sender:props.by};
  render(<ChannelMessages {...props} posts={[post,response]} manage={manage}
    room={{id:"ops",name:"Ops",saved:[post.id],following:[post.id],read_through:position(response)}}/>);
  expect(screen.queryByText("Unread")).toBeNull();
  expect(screen.getByText("Initial")).toBeInTheDocument();
  fireEvent.click(button("Unfollow thread"));
  fireEvent.click(button("Remove from saved"));
  fireEvent.click(button("Edit message"));
  fireEvent.change(screen.getByLabelText("Correct message"),{target:{value:"Correction"}});
  await act(async()=>{ fireEvent.click(button("Save correction")); });
  expect(manage.mock.calls.map(([x])=>x)).toEqual([
    {action:"follow",post:"one",active:false},{action:"save",post:"one",active:false},
    {action:"edit",post:"one",version:"v1",text:"Correction"},
  ]);
});

it("only offers a shared clarification to its designated reader", async () => {
  const waiting: Post = {...response, sender:"agent:CRM", agent:"crm", analysis_state:"waiting",
    text:"Which denominator?", clarification_for:"user:ana", needs_input:false};
  const manage = vi.fn(async () => true);
  const {rerender} = render(<ChannelMessages {...props} manage={manage} posts={[root, waiting]} />);
  expect(screen.queryByText("Clarify in thread")).toBeNull();
  expect(screen.getByText("Waiting for ana")).toBeVisible();
  rerender(<ChannelMessages {...props} manage={manage} posts={[root, {...waiting,needs_input:true}]} />);
  fireEvent.click(button("Clarify in thread"));
  fireEvent.change(screen.getByLabelText("Shared clarification"), {target:{value:"Use deliveries."}});
  await act(async () => { fireEvent.click(button("Post clarification")); });
  expect(manage).toHaveBeenCalledExactlyOnceWith({action:"clarify", post:"two", text:"Use deliveries."});
});
