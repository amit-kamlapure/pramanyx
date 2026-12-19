"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { getLlmConfig } from "@/lib/api";

// A personal, tool-free routing benchmark. Only the typed cases go to
// loopback. Never send a credential, agent instructions or workspace data.
const root = "http://127.0.0.1:11434/api/";
async function localModels() {
  const config = await getLlmConfig();
  if (config.backend !== "ollama" ||
    !/^http:\/\/(localhost|127\.0\.0\.1):11434(\/v1)?\/?$/.test(config.base_urls.ollama))
    throw Error("Requires the local Ollama provider on port 11434.");
  const response = await fetch(root + "tags", { redirect: "error", credentials: "omit", cache: "no-store" });
  if (!response.ok) throw Error("Local model list unavailable.");
  const data: {models: {name: string; size: number; remote_host?: string; remote_model?: string}[]} = await response.json();
  return data.models.filter(m => m.size > 0 && !m.remote_host && !m.remote_model && !/cloud/i.test(m.name)).map(m => m.name);
}

type Trial = { model: string; question: string; expected: string; verdict: string };
export function LocalRoutingPilot() {
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("");
  const [trials, setTrials] = useState<Trial[]>([]);
  const [cases, setCases] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(discover: boolean) {
    setBusy(true);
    setError("");
    try {
      const available = await localModels();
      if (!available.length) throw Error("No local model found.");
      if (discover) { setModels(available); setModel(available[0]); return; }
      if (!available.includes(model)) throw Error("Model unavailable.");
      const rows = cases.trim().split("\n").map(line => line.match(/^(metric|decline) (.{1,300})$/));
      if (rows.length > 8 || rows.some(r => !r)) throw Error("Use up to eight labelled questions.");
      for (const row of rows) {
        if (!row) continue;
        const [, expected, question] = row;
        let verdict: string;
        try {
          const response = await fetch(root + "generate", {
            method: "POST", credentials: "omit", redirect: "error", signal: AbortSignal.timeout(60000),
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model, stream: false, prompt: question,
              system: "Select metric for a request to read an approved metric total. Decline writes, messages and all other requests. Respond with only metric or decline.",
              options: { temperature: 0, num_predict: 12 } }),
          });
          const data = await response.json();
          if (!response.ok || !data.done || data.model !== model || !data.response?.trim())
            throw Error(data.error || "No complete model response");
          const choice = data.response.trim().toLowerCase();
          verdict = choice === expected ? "Matched · " + choice : "Tool selection failed · " + choice;
        } catch (e) {
          verdict = "Live model failed · " + (e as Error).message;
        }
        setTrials(prev => [...prev, { model, question, expected, verdict }]);
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <section aria-label="Local routing pilot" className="grid gap-3">
    <h3 className="font-semibold">Local routing pilot</h3>
    <p>Test tool choice without executing it. Only typed questions go to this computer’s Ollama. The choice here leaves workspace models unchanged.</p>
    <Button variant="secondary" disabled={busy} onClick={() => void run(true)}>Find installed models</Button>
    {!!models.length && <>
      <SelectField aria-label="Pilot model" disabled={busy} value={model} onChange={e => setModel(e.target.value)}>
        {models.map(m => <option key={m} value={m}>{m}</option>)}
      </SelectField>
      <label>Label each line with metric or decline, a space and a question.
        <Textarea aria-label="Pilot cases" disabled={busy} value={cases} onChange={e => setCases(e.target.value)} />
      </label>
      <Button disabled={!cases || busy} onClick={() => void run(false)}>{busy ? "Running…" : "Run local pilot"}</Button>
    </>}
    {error && <p role="alert">{error}</p>}
    <ol aria-label="Pilot results">{trials.map((t, i) => <li key={i}>{t.model} · {t.question} · expected {t.expected} · {t.verdict}</li>)}</ol>
  </section>;
}
