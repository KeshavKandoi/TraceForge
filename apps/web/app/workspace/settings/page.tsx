import { redirect } from "next/navigation";
import { headers } from "next/headers";
import { ingestionEndpoint } from "../config";
import Dashboard from "../dashboard";

export const dynamic = "force-dynamic";

export default async function SettingsPage() {
  if (process.env.TRACEFORGE_MULTI_USER !== "1") redirect("/workspace");
  return <Dashboard ingestionEndpoint={ingestionEndpoint((await headers()).get("host"))} localPreview={false} multiUser initialPage="Settings" />;
}
