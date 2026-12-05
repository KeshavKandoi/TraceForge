import { redirect } from "next/navigation";
import { hasAccountSession } from "./account-session";
import AccountForm from "./account-form";

export type AccountPageProps = { searchParams: Promise<{ next?: string | string[]; created?: string | string[] }> };

export async function accountPage(mode: "login" | "signup", { searchParams }: AccountPageProps) {
  if (process.env.TRACEFORGE_MULTI_USER !== "1") redirect("/workspace");
  const { next, created } = await searchParams;
  const nextPath = typeof next === "string" && /^\/workspace(?:\/settings|\?(?:trace=[a-f0-9]{32}|view=(?:integrations|traces|services|sampling|intelligence)))?$/.test(next)
    ? next : "/workspace";
  if (await hasAccountSession()) redirect(nextPath);
  return <AccountForm mode={mode} nextPath={nextPath} accountCreated={mode === "login" && created === "1"} />;
}
