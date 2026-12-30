import http from "k6/http";
import { check } from "k6";

export const options = {
  scenarios: { local: { executor: "shared-iterations", vus: 8, iterations: 160, maxDuration: "25s" } },
  thresholds: { checks: ["rate==1"] },
  summaryTrendStats: ["med","p(95)","p(99)","p(99.5)"]
};
export default function () {
  const base = "http://127.0.0.1:" + __ENV.LOCAL_PORT;
  const result = http.get(base+"/api/v1/knowledge?q=timeout", {
    headers: {Authorization: "Bearer "+__ENV.LOCAL_SESSION}
  });
  check(result, {"local authenticated lookup": r => r.status===200 && Array.isArray(r.json().items)});
}
export function handleSummary(data) {
  const metrics = {};
  for (const key of ["http_req_duration","http_reqs","checks","vus_max"]) metrics[key] = data.metrics[key].values;
  return {stdout: JSON.stringify(metrics)};
}
