import { headers } from "next/headers";
import { localPreviewToken } from "../local-preview";
import { ingestionEndpoint } from "./config";
import Dashboard from "./dashboard";

export const dynamic = "force-dynamic";

export default async function Workspace() {
  const host = (await headers()).get("host");
  const localPreview = Boolean(localPreviewToken(host));
  return <Dashboard ingestionEndpoint={ingestionEndpoint(host)} localPreview={localPreview} multiUser={process.env.TRACEFORGE_MULTI_USER === "1"} />;
}
