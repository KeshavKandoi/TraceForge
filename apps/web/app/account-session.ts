import "server-only";
import { cookies } from "next/headers";

export async function hasAccountSession() {
  const session = (await cookies()).get("__Host-traceforge-session")?.value;
  if (!session || !/^[A-Za-z0-9_-]{43}$/.test(session)) return false;
  try {
    const response = await fetch(
      `${process.env.TRACEFORGE_API_URL ?? "http://127.0.0.1:8000"}/api/v1/auth/session`,
      {
        headers: { Cookie: `__Host-traceforge-session=${session}` },
        cache: "no-store",
        signal: AbortSignal.timeout(5000),
      },
    );
    return response.ok;
  } catch {
    return false;
  }
}
