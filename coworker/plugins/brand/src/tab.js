// The standalone shell rewrites its title on navigation and may replace the title node.
export function nameTheTab(doc = document, Observer = MutationObserver) {
  const restore = () => {
    if (doc.title !== "Coworker") doc.title = "Coworker";
  };
  restore();
  const observer = new Observer(restore);
  observer.observe(doc.head, { childList: true, characterData: true, subtree: true });
  return () => observer.disconnect();
}
