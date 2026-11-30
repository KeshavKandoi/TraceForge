import { headers } from "next/headers";
import { localPreviewToken } from "../local-preview";
import { ingestionEndpoint } from "./config";
import Dashboard from "./dashboard";

export const dynamic = "force-dynamic";

export default async function Workspace() {
  const localPreview = Boolean(localPreviewToken((await headers()).get("host")));
  return <Dashboard ingestionEndpoint={ingestionEndpoint()} localPreview={localPreview} multiUser={process.env.TRACEFORGE_MULTI_USER === "1"} />;
}
