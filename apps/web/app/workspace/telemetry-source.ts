"use client";

import { createContext, useContext } from "react";
import { apiRequest } from "../api-request";

export const DemoTelemetry = createContext<typeof apiRequest | null>(null);

export function useTelemetry() {
  const demoRequest = useContext(DemoTelemetry);
  return { request: demoRequest ?? apiRequest, demo: demoRequest !== null };
}
