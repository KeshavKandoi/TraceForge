import { redirect } from "next/navigation";
import { ingestionEndpoint } from "../config";
import Dashboard from "../dashboard";

export const dynamic = "force-dynamic";

export default function SettingsPage() {
  if (process.env.TRACEFORGE_MULTI_USER !== "1") redirect("/workspace");
  return <Dashboard ingestionEndpoint={ingestionEndpoint()} localPreview={false} multiUser initialPage="Settings" />;
}
