"use client";

import { useState } from "react";
import Dashboard from "../workspace/dashboard";
import { DemoTelemetry } from "../workspace/telemetry-source";
import { createDemoTelemetry } from "./demo-telemetry";

export default function DemoPage() {
  const [request] = useState(() => createDemoTelemetry(Date.now()));

  return <DemoTelemetry.Provider value={request}>
    <Dashboard ingestionEndpoint="" localPreview={false} multiUser={false}/>
  </DemoTelemetry.Provider>;
}
