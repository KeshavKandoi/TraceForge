import { redirect } from "next/navigation";
import { hasAccountSession } from "./account-session";
import Landing from "./landing";

export default async function Home({ searchParams }: {
  searchParams: Promise<{ trace?: string | string[] }>;
}) {
  const { trace } = await searchParams;
  if (typeof trace === "string" && /^[0-9a-f]{32}$/.test(trace)) {
    redirect(`/workspace?trace=${trace}`);
  }
  const accountMode = process.env.TRACEFORGE_MULTI_USER === "1";
  const signedIn = accountMode && await hasAccountSession();
  return <Landing accountMode={accountMode} signedIn={signedIn} />;
}
