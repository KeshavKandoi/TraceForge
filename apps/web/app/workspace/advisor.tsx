import { useState } from "react";
import { apiRequest } from "../api-request";

export default function Advisor({ trace, ids }: { trace: string; ids: string[] }) {
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  if (ids.length < 2) return null;

  async function prioritize() {
    setBusy(true);
    try {
      const response = await apiRequest("advisor/" + trace, { method: "POST", body: "{}",
        headers: { "Content-Type": "application/json", "x-traceforge-consent": "diagnostic-rule-ids" } });
      if (!response.ok) throw Error();
      const result = await response.json();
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
    <p>With your approval, the workspace provider receives these rule IDs and predefined check labels for this request.</p>
    <code>{ids.join(", ")}</code>
    <button disabled={busy} onClick={() => void prioritize()}>{busy ? "Requesting order…" : "Allow one request and prioritize checks"}</button>
    <p role="status">{message}</p>
  </details>;
}
