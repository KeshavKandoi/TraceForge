export const sessionChangeKey = "traceforge-session-change";

export function notifySessionChange() {
  try {
    localStorage.setItem(sessionChangeKey, crypto.randomUUID());
  } catch {
    // Session verification still runs when other tabs become visible.
  }
}
