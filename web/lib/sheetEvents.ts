/** Other tabs only receive an invalidation. Re-read under the current session
 * so neither sheet contents nor optimistic edits cross the trust boundary. */
const topic = "pramanyx:sheet-change";
export function notifySheet(id: string) {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(topic, { detail: id }));
  try {
    const channel = new BroadcastChannel(topic);
    channel.postMessage(id);
    channel.close();
  } catch { /* Other tabs can still refresh on focus. */ }
}

export function watchSheet(id: string, refresh: () => void) {
  const local = (e: Event) => { if ((e as CustomEvent).detail === id) refresh(); };
  window.addEventListener(topic, local);
  let channel: BroadcastChannel | undefined;
  try {
    channel = new BroadcastChannel(topic);
    channel.onmessage = e => { if (e.data === id) refresh(); };
  } catch { /* BroadcastChannel may be unavailable. */ }
  return () => { window.removeEventListener(topic, local); channel?.close(); };
}
