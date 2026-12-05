export const sessionRejectedEvent = "traceforge-session-rejected";

export async function apiRequest(path: string, options: RequestInit = {}, timeout = 16_000) {
  const deadline = AbortSignal.timeout(timeout);
  const response = await fetch(`/api/${path}`, {
    cache: "no-store",
    ...options,
    signal: options.signal ? AbortSignal.any([options.signal, deadline]) : deadline,
  });
  if (response.status === 401 && !options.signal?.aborted &&
      !/^auth\/(?:login|signup|session)$/.test(path)) {
    window.dispatchEvent(new Event(sessionRejectedEvent));
  }
  return response;
}
