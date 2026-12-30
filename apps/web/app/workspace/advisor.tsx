import { useState } from "react";
import { apiRequest } from "../api-request";

export default function Advisor({ trace, ids }: { trace: string; ids: string[] }) {
  const [message, setMessage] = useState("");
  const [checks, setChecks] = useState<{rule:string; check:string; span_ids:string[];
    support:string[]; contradictions:string[]; missing:string[]}[]>([]);
  const [busy, setBusy] = useState(false);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  if (ids.length < 2) return null;

  async function prioritize() {
    setChecks([]);
    setBusy(true);
    try {
      const headers = new Headers({ "Content-Type": "application/json", "x-traceforge-consent": "diagnostic-rule-ids" });
      if (provider) {
        headers.set("x-traceforge-provider", provider);
        headers.set("x-traceforge-model", model.trim());
        headers.set("x-traceforge-provider-key", key.trim());
        setKey("");
      }
      const response = await apiRequest("advisor/" + trace, { method: "POST", body: "{}",
        headers });
      if (!response.ok) throw Error();
      const result = await response.json();
      setChecks(result.diagnostics ?? []);
      const suffix = result.evidence_refs?.length ? ` (refs: ${result.evidence_refs.join(", ")})` : "";
      setMessage(result.assisted ? "Model-suggested order · " + result.order.join(" → ") + suffix :
        `Local order retained (${result.fallback_reason || "provider disabled or rate limited"}).`);
    } catch {
      setMessage("Using local checks. Advice unavailable.");
    } finally {
      setBusy(false);
    }
  }
  return <details className="panel">
    <summary>Optional diagnostic ordering</summary>
    <p>With your approval, the selected provider receives these rule IDs and predefined check labels for this request.</p>
    <code>{ids.join(", ")}</code>
    <fieldset disabled={busy}>
      <legend>Provider for this request</legend>
      <select aria-label="Provider" value={provider} onChange={event => {
        setProvider(event.target.value);
        setKey("");
        setModel("");
      }}>
        <option value="">Workspace default</option>
        {["openai", "anthropic", "gemini", "groq", "openrouter"].map(name =>
          <option key={name} value={name}>{name}</option>)}
      </select>
      {provider && <>
        <label>Model <input value={model} onChange={event => setModel(event.target.value)} /></label>
        <label>One-time API key <input type="password" autoComplete="off" value={key}
          onChange={event => setKey(event.target.value)} /></label>
      </>}
    </fieldset>
    <button disabled={busy || Boolean(provider && (!key.trim() || !model.trim()))} onClick={() => void prioritize()}>{busy ? "Requesting order…" : "Allow one request and prioritize checks"}</button>
    {checks.map(item => <details key={item.rule}>
      <summary>{item.check}</summary>
      <p>Local observations for {item.span_ids.join(", ")}</p>
      <p>{item.support.join(" · ")}</p>
      {!!item.contradictions.length && <p>Contradictions · {item.contradictions.join(" · ")}</p>}
      {!!item.missing.length && <p>Still needed · {item.missing.join(" · ")}</p>}
    </details>)}
    <p role="status">{message}</p>
  </details>;
}
