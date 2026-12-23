/** Start a component's read after synchronous effect cleanup. An abandoned mount
 * (including Strict Mode replay) sends nothing. Every surviving mount still reads
 * for itself, and cleanup cancels outstanding fetches where supported. */
export function scheduleRead(start: (signal: AbortSignal) => void, delayMs = 0): () => void {
  const controller = new AbortController();
  const run = () => {
    if (!controller.signal.aborted) start(controller.signal);
  };
  const timer = delayMs ? setTimeout(run, delayMs) : undefined;
  if (!delayMs) queueMicrotask(run);
  return () => { clearTimeout(timer); controller.abort(); };
}
