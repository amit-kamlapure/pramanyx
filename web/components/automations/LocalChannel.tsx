"use client";

import styles from "../agentops/Ops.module.css";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Envelope = {
  id: string; thread: string; sequence: number; text: string;
  sender: "operator" | "automation"; recipient: string;
};
type Proposal = { revision: number; recipient: string; text: string };

// Both endpoints live only for the lifetime of this view. There is deliberately
// no adapter for network delivery or access to workspace grants.
function openChannel(log: (line: string) => void, receive: (e: Envelope) => void) {
  const { port1: client, port2: bot } = new MessageChannel();
  const sessions = new Map<string, number>();
  const seen = new Set<string>();
  const delivered = new Set<string>();
  let pending: Proposal | undefined;
  let revision = 0;
  client.onmessage = ({ data }: MessageEvent<Envelope>) => {
    receive(data);
    // Feed the delivery back through the same ingress as all channel posts.
    client.postMessage(data);
  };
  bot.onmessage = ({ data: e }: MessageEvent<Envelope>) => {
    if (e.sender === "automation") return log("Ignored own post · " + e.id);
    if (seen.has(e.id)) return log("Duplicate ignored · " + e.id);
    const last = sessions.get(e.thread);
    if (e.sequence !== (last ?? 0) + 1) {
      return log("Out of order · " + e.id + " · expected " + ((last ?? 0) + 1));
    }
    seen.add(e.id);
    sessions.set(e.thread, e.sequence);
    log("Accepted " + e.id + " · sessions " + sessions.size);
    // Only a new thread triggers the acknowledgement rule.
    if (last === undefined) bot.postMessage({
      ...e, sender: "automation", id: "ack-" + e.id, text: "Received " + e.text,
    });
  };
  return {
    send: (e: Envelope) => client.postMessage(e),
    propose(recipient: string, text: string) {
      if (pending) log("Superseded v" + pending.revision + " · " + pending.recipient);
      pending = { revision: ++revision, recipient, text };
      log("Pending v" + revision + " · " + recipient);
      return pending;
    },
    approve(snapshot: Proposal) {
      const key = "approval-" + snapshot.revision;
      // Only the exact immutable revision currently pending can be consumed.
      if (snapshot !== pending || delivered.has(key)) {
        log("Refused v" + snapshot.revision + " · " + snapshot.recipient + " · stale or consumed");
        return;
      }
      pending = undefined;
      delivered.add(key);
      log("Approved v" + snapshot.revision + " · " + snapshot.recipient);
      bot.postMessage({ ...snapshot, id: key, thread: key, sequence: 1, sender: "automation" });
    },
    close() { client.close(); bot.close(); },
  };
}

export function LocalChannel() {
  const channel = useRef<ReturnType<typeof openChannel> | null>(null);
  const [audit, setAudit] = useState<string[]>([]);
  const [inbox, setInbox] = useState<Envelope[]>([]);
  const [posts, setPosts] = useState<Envelope[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [text, setText] = useState("");
  const [recipient, setRecipient] = useState("Review");
  const [sequence, setSequence] = useState("1");
  useEffect(() => {
    const instance = openChannel(line => setAudit(prev => [...prev, line]), e => setInbox(prev => [...prev, e]));
    channel.current = instance;
    return () => { instance.close(); channel.current = null; };
  }, []);
  const ready = !!recipient.trim() && !!text.trim();
  return <section aria-label="Disposable channel" className="grid gap-4 max-w-4xl">
    <div><h2 className={styles.heading}>Disposable channel</h2>
      <p className="text-sm">Browser only · Leaving this view deletes its messages and decisions. Nothing leaves this tab.</p></div>
    <div className="flex flex-wrap gap-3 items-end">
      <label>Local inbox<Input value={recipient} maxLength={48} onChange={e => setRecipient(e.target.value)} /></label>
      <label className="flex-1">Message<Input value={text} maxLength={300} onChange={e => setText(e.target.value)} /></label>
      <label>Sequence<Input type="number" min={1} value={sequence} onChange={e => setSequence(e.target.value)} /></label>
    </div>
    <div className="flex gap-3 flex-wrap">
      <Button disabled={!ready || !Number.isSafeInteger(+sequence) || +sequence < 1} onClick={() => {
        const post: Envelope = { id: "post-" + (posts.length + 1), thread: recipient.trim(), sequence: +sequence,
          text: text.trim(), recipient: recipient.trim(), sender: "operator" };
        channel.current?.send(post);
        setPosts([...posts, post]);
      }}>Post event</Button>
      <Button variant="secondary" disabled={!ready} onClick={() => {
        const next = channel.current?.propose(recipient.trim(), text.trim());
        if (next) setProposals([...proposals, next]);
      }}>{proposals.length ? "Submit revision" : "Request local approval"}</Button>
    </div>
    <p className="text-sm">Each inbox has one thread. Start at 1 and increment for replies. Only the opening event sends an acknowledgement. Approval sends the reviewed message directly.</p>
    {posts.map(e => <div key={e.id} className="flex gap-3 items-center">
      <Button variant="outline" size="sm" onClick={() => channel.current?.send(e)}>Replay {e.id}</Button>
      {e.recipient} · #{e.sequence} · {e.text}</div>)}
    {proposals.map(p => <div key={p.revision} className="flex gap-3 items-center">
      <Button variant="outline" size="sm" onClick={() => channel.current?.approve(p)}>Approve v{p.revision}</Button>
      {p.recipient} · {p.text}</div>)}
    <div className={styles.testLists}>
      <div><h3 className="font-semibold">Local deliveries · {inbox.length}</h3>
        <ul aria-label="Received messages">{inbox.map((e, i) => <li key={i}>{e.recipient} · {e.text}</li>)}</ul></div>
      <div><h3 className="font-semibold">Channel audit</h3>
        <ol aria-label="Decision history">{audit.map((line, i) => <li key={i}>{line}</li>)}</ol></div>
    </div>
  </section>;
}
