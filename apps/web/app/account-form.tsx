"use client";

import Link from "next/link";
import { Mail, UserRound, Workflow } from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";

import { apiRequest } from "./api-request";
import { notifySessionChange } from "./session-events";
import PasswordInput from "./password-input";

export default function AccountForm({ mode, nextPath, accountCreated }: { mode: "login" | "signup"; nextPath: string; accountCreated: boolean }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const inFlight = useRef(false);
  useEffect(() => setReady(true), []);
  const signup = mode === "signup";
  const timeoutMessage = signup ? "The request timed out. Try logging in before submitting again." : "Sign-in timed out. Try again.";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || inFlight.current) return;
    inFlight.current = true;
    const values = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    let navigating = false;
    try {
      const response = await apiRequest(`auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: values.get("email"), password: values.get("password"),
          ...(signup ? { username: String(values.get("username") ?? "").trim() } : {}) }),
      }, 30_000);
      const result = await response.json().catch(() => null);
      if (response.ok && result?.signed_in === !signup) {
        navigating = true;
        if (signup) location.replace(`/login?created=1&next=${encodeURIComponent(nextPath)}`);
        else {
          notifySessionChange();
          location.assign(nextPath);
        }
        return;
      }
      if (response.status >= 500) {
        setError(response.status === 504 ? timeoutMessage : "The account service is temporarily unavailable. Try again shortly.");
        return;
      }
      setError(typeof result?.detail === "string" ? result.detail : signup ? "Could not create an account." : "Could not sign in.");
    } catch (failure) {
      setError(failure instanceof DOMException && failure.name === "TimeoutError"
        ? timeoutMessage
        : "Could not reach the account service. Check your connection and try again.");
    } finally {
      if (!navigating) {
        inFlight.current = false;
        setBusy(false);
      }
    }
  }

  const alternate = signup ? "/login" : "/signup";
  return <main className="account-page account-static">
    <div className="account-form-column">
    <Link className="account-brand" href="/"><Workflow size={22} /> TraceForge</Link>
    <form className="panel login" method="post" onSubmit={submit} aria-busy={busy}>
      <h1>{signup ? "Create your account" : "Log in"}</h1>
      {accountCreated && <p role="status">Account created. Log in to open your workspace.</p>}
      {signup && <>
        <label htmlFor="account-username">Username</label>
        <div className="account-field">
          <UserRound className="account-field-icon" size={17} aria-hidden="true" />
          <input id="account-username" name="username" autoComplete="nickname" minLength={2} maxLength={40} required />
        </div>
      </>}
      <label htmlFor="account-email">Email</label>
      <div className="account-field">
        <Mail className="account-field-icon" size={17} aria-hidden="true" />
        <input id="account-email" name="email" type="email" autoComplete="email" maxLength={254} required />
      </div>
      <label htmlFor="account-password">Password</label>
      <PasswordInput id="account-password" name="password" autoComplete={signup ? "new-password" : "current-password"}
        minLength={signup ? 12 : undefined} maxLength={128} required />
      {signup && <small>Use at least 12 characters.</small>}
      {error && <p role="alert">{error}</p>}
      <button type="submit" className="accent" disabled={!ready || busy}>{busy ? (signup ? "Creating account…" : "Signing in…") : signup ? "Create account" : "Log in"}</button>
      <Link href={`${alternate}?next=${encodeURIComponent(nextPath)}`}>
        {signup ? "Already have an account? Log in" : "Don’t have an account? Sign up"}
      </Link>
    </form>
    </div>
  </main>;
}
