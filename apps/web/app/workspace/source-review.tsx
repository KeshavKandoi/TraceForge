import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../api-request";

type Review = {
  commit: string; repository: string; path: string; first: number; excerpt: string[];
  candidate: { pattern?: string; evidence_rule?: string; diff: string; hypothesis: string; risk: string; verification: string; rollback: string } | null;
};

export default function SourceReview({ token, frames }: { token: string; frames: string[] }) {
  const [review, setReview] = useState<Review>();
  const [message, setMessage] = useState("");
  const [releases, setReleases] = useState<{environment: string; commit: string; observed: string}[]>([]);
  const [history, setHistory] = useState("");
  const commitField = useRef<HTMLInputElement | null>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function deployments() {
    setHistory("Loading deployments…");
    setReleases([]);
    try {
      const response = await apiRequest("source/deployments", {
        headers: token ? { authorization: "Bearer " + token } : undefined
      });
      if (!response.ok) throw Error();
      const items = await response.json();
      setReleases(items);
      setHistory(items.length ? "Select the release that served this request." : "No successful deployments recorded.");
    } catch {
      setHistory("Deployment history unavailable. You can enter a known revision.");
    }
  }

  async function inspect(values: FormData) {
    pending.current?.abort();
    const current = new AbortController();
    pending.current = current;
    setReview(undefined);
    setMessage("Checking commit and source…");
    const query = new URLSearchParams();
    for (const name of ["commit", "path", "line", "seconds"]) query.set(name, String(values.get(name)));
    try {
      const response = await apiRequest("source/review?" + query, {
        headers: token ? { authorization: "Bearer " + token } : undefined, signal: current.signal
      });
      if (current.signal.aborted) return;
      if (!response.ok) {
        setMessage(response.status === 404 ? "No repository configured for this workspace." :
          "Review unavailable. Check the installation, commit, Python file and line.");
        return;
      }
      const data: Review = await response.json();
      if (!current.signal.aborted) {
        setReview(data);
        setMessage(data.candidate ? "Proposed edit · behavioral verification pending" :
          "No supported edit here. Inspect resource lifetime and caller deadlines.");
      }
    } catch {
      if (!current.signal.aborted) setMessage("Could not read source. Retry the request.");
    }
  }

  return <details className="panel">
    <summary>Inspect source at a deployed commit</summary>
    <p>Use the release SHA and repository path (.py, .js, .ts). This reads the configured GitHub repository and displays private source here.</p>
    {frames.length > 0 && <p>Recorded locations · {frames.join(" · ")}</p>}
    <button onClick={() => void deployments()}>Find latest releases</button>
    <p role="status">{history}</p>
    {releases.map(release => <button key={release.environment} onClick={() => {
      pending.current?.abort();
      setReview(undefined);
      setMessage("");
      if (commitField.current) commitField.current.value = release.commit;
    }}>{release.environment} · {new Date(release.observed).toLocaleString()} · {release.commit.slice(0, 10)}</button>)}
    <form onChange={() => { pending.current?.abort(); setReview(undefined); setMessage(""); }}
      onSubmit={event => { event.preventDefault(); void inspect(new FormData(event.currentTarget)); }}>
      <label>Commit SHA <input ref={commitField} name="commit" required pattern="[a-f0-9]{40}" maxLength={40}/></label>
      <label>Source path <input name="path" required maxLength={200} defaultValue={frames[0]?.split(":")[0]}/></label>
      <label>Line <input name="line" type="number" required min={1} max={64000} defaultValue={frames[0]?.split(":")[1]}/></label>
      <label>Timeout in seconds <input name="seconds" type="number" required min={1} max={300}/></label>
      <button>Review change</button>
    </form>
    <p role="status">{message}</p>
    {review && <>
      <p>{review.repository} · {review.path} · {review.commit}</p>
      <pre style={{overflowX:"auto"}}>{review.excerpt.map((line, i) => (review.first+i) + "  " + line).join("\n")}</pre>
      {review.candidate && <>
        <h4>{review.candidate.hypothesis}</h4>
        {(review.candidate.pattern || review.candidate.evidence_rule) && (
          <p><small>Pattern: {review.candidate.pattern || "custom"}{review.candidate.evidence_rule ? ` · Rule: ${review.candidate.evidence_rule}` : ""}</small></p>
        )}
        <pre style={{overflowX:"auto"}}>{review.candidate.diff}</pre>
        <p>{review.candidate.risk}</p><p>{review.candidate.verification}</p><p>{review.candidate.rollback}</p>
      </>}
    </>}
  </details>;
}
