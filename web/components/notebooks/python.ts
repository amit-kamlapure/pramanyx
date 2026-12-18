import type { TypedQueryResult } from "@/lib/api";
import { runtimeAssets } from "./runtimeAssets";

// This is an allowlist for a small analytical language, not an attempt to
// sandbox CPython by removing a handful of builtins. The worker also lives in
// an opaque origin, with no network, credentials or access to the application.
const program = String.raw`
import ast, contextlib, json, math, statistics

def _run(source, data):
    tree = ast.parse(source, mode="exec")
    allowed = (
        ast.Module, ast.Expr, ast.Assign, ast.AugAssign, ast.Name, ast.Load, ast.Store,
        ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice,
        ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.operator, ast.unaryop,
        ast.boolop, ast.cmpop, ast.If, ast.IfExp, ast.For, ast.Break, ast.Continue,
        ast.Call, ast.keyword, ast.Attribute, ast.ListComp, ast.SetComp, ast.DictComp,
        ast.GeneratorExp, ast.comprehension, ast.JoinedStr, ast.FormattedValue,
    )
    methods = {"get", "items", "keys", "values", "append", "extend", "count", "index",
               "split", "strip", "join", "upper", "lower", "replace", "startswith", "endswith",
               "mean", "median", "stdev", "pstdev", "variance", "mode", "sqrt", "ceil",
               "floor", "log", "log10", "exp", "isfinite", "pi", "e", "sin", "cos"}
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise ValueError(type(node).__name__ + " is unavailable. Use the built-in math and statistics modules directly.")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError("Private names are unavailable.")
        if isinstance(node, ast.Attribute) and (node.attr not in methods or not isinstance(node.ctx, ast.Load)):
            raise ValueError("Unavailable attribute: " + node.attr)
        if isinstance(node, ast.Call) and not isinstance(node.func, (ast.Name, ast.Attribute)):
            raise ValueError("Use a named function.")
    functions = (abs, all, any, bool, dict, enumerate, float, int, len, list, max, min,
                 print, range, reversed, round, set, sorted, str, sum, tuple, zip)
    env = {"__builtins__": {f.__name__: f for f in functions}, "math": math, "statistics": statistics}
    env.update(json.loads(data))
    class Output:
        text = ""
        def write(self, value):
            if len(self.text) + len(value) > 32000:
                raise ValueError("Output exceeds 32,000 characters. Print fewer values.")
            self.text += value
            return len(value)
        def flush(self):
            pass
    out = Output()
    last = tree.body.pop().value if tree.body and isinstance(tree.body[-1], ast.Expr) else None
    with contextlib.redirect_stdout(out):
        exec(compile(tree, "<cell>", "exec"), env)
        if last is not None:
            value = eval(compile(ast.Expression(last), "<cell>", "eval"), env)
            if value is not None:
                print(value)
    return out.text

_run(_cell, _data)
`;

// The runtime sees only these in-memory files. Even bootstrap fetches are
// denied by the frame's CSP unless satisfied here without touching a network.
const worker = String.raw`
self.importScripts = () => { throw Error("Script loading is disabled."); };
self.Worker = self.SharedWorker = undefined;
self.onmessage = async ({ data: { assets, source, input, program } }) => {
  self.onmessage = null;
  try {
    const indexURL = "https://runtime.invalid/";
    self.fetch = async url => {
      const address = new URL(url.url || url, indexURL);
      const name = address.pathname.slice(1);
      if (address.href !== indexURL + name || !Object.hasOwn(assets, name)) throw Error("Package loading is disabled.");
      return new Response(assets[name], {headers: {"Content-Type": name.endsWith(".wasm") ? "application/wasm" : "application/octet-stream"}});
    };
    const py = await self.loadPyodide({indexURL, jsglobals: Object.create(null)});
    py.globals.set("_cell", source);
    py.globals.set("_data", input);
    const text = py.runPython(program);
    self.postMessage({ text: String(text).slice(0, 32000) });
  } catch (error) {
    self.postMessage({ error: String(error).trim().split("\n").slice(-3).join("\n").slice(0, 1200) });
  }
};
`;

// Emscripten requires dynamic code generation inside this isolated context.
// Only the bridge gets the nonce. Cell source is always sent as data.
const shell = (nonce: string) => `<!doctype html><meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; connect-src 'none'; script-src 'nonce-${nonce}' 'unsafe-eval'; worker-src blob:; base-uri 'none'; form-action 'none'">
<script nonce="${nonce}">
window.onmessage = event => {
  if (event.source !== parent || !event.ports[0]) return;
  window.onmessage = null;
  const port = event.ports[0];
  try {
    const { code, ...args } = event.data;
    const url = URL.createObjectURL(code);
    const job = new Worker(url);
    const stop = () => { job.terminate(); URL.revokeObjectURL(url); };
    window.addEventListener("pagehide", stop, {once: true});
    job.onmessage = e => { stop(); port.postMessage(e.data); };
    job.onerror = () => { stop(); port.postMessage({error: "The Python worker could not start."}); };
    port.onmessage = stop;
    job.postMessage(args);
  } catch { port.postMessage({error: "This browser cannot isolate Python."}); }
};
</script>`;

// The hosted gateway sets no-store. Reuse immutable, integrity-checked blobs
// in this tab only. No notebook input or interpreter state enters this cache.
let runtime: { code: Blob; assets: Record<string, Blob> } | undefined;

async function loadRuntime(signal: AbortSignal) {
  if (runtime) return runtime;
  const files = await Promise.all(Object.entries(runtimeAssets).map(async ([name, integrity]) => {
    const url = new URL("/notebooks/runtime", window.location.origin);
    url.searchParams.set("asset", name);
    const response = await fetch(url, {
      signal, integrity, credentials: "omit", mode: "same-origin", redirect: "error", referrerPolicy: "no-referrer",
    }).catch(() => {
      signal.throwIfAborted();
      throw new Error(`Could not download or verify ${name}. Check the connection and Pyodide 0.27.7 installation.`);
    });
    if (!response.ok) throw new Error("Python runtime unavailable. Install pyodide@0.27.7 in the web app.");
    return [name, await response.blob()] as const;
  }));
  const { "pyodide.js": loader, "pyodide.asm.js": emscripten, ...assets } = Object.fromEntries(files);
  // Pyodide supports preloading its module factory. Avoid dynamic script
  // imports from the opaque worker, including during initial startup.
  const code = new Blob([loader, "\n", emscripten, "\n", worker], { type: "text/javascript" });
  runtime = { code, assets };
  return runtime;
}

export async function runPython(source: string, result: TypedQueryResult | undefined, signal: AbortSignal) {
  const input = JSON.stringify({ columns: result?.columns ?? [], rows: result?.rows ?? [], truncated: !!result?.truncated });
  if (input.length > 2_000_000) throw new Error("Reduce the SQL result to under 2 million characters for Python.");
  const { code, assets } = await loadRuntime(signal);
  signal.throwIfAborted();
  const frame = document.createElement("iframe");
  frame.hidden = true;
  frame.setAttribute("sandbox", "allow-scripts");
  frame.srcdoc = shell(btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(18)))));
  const { port1, port2 } = new MessageChannel();
  let cleanup = () => {};
  return new Promise<string>((resolve, reject) => {
    const stop = () => reject(new Error("Python stopped."));
    const timer = window.setTimeout(() => reject(new Error("Python exceeded the 20 second limit.")), 20000);
    signal.addEventListener("abort", stop, { once: true });
    port1.onmessage = ({ data }) => {
      if (typeof data?.text === "string") resolve(data.text);
      else reject(new Error(data?.error || "Python could not finish."));
    };
    frame.onload = () => {
      frame.contentWindow?.postMessage({ code, program, source, input, assets }, "*", [port2]);
    };
    document.body.appendChild(frame);
    cleanup = () => {
      window.clearTimeout(timer);
      signal.removeEventListener("abort", stop);
      port1.postMessage("stop");
      port1.close();
      frame.remove();
    };
  }).finally(() => cleanup());
}
