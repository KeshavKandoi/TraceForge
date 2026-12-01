"use client";

import TraceRoutes from "./trace-routes";

import Link from "next/link";
import { Mail, UserRound, Workflow } from "lucide-react";
import { FormEvent, useState } from "react";

import PasswordInput from "./password-input";

export default function AccountForm({ mode, nextPath }: { mode: "login" | "signup"; nextPath: string }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: values.get("email"), password: values.get("password"),
          ...(signup ? { username: String(values.get("username") ?? "").trim() } : {}) }),
      });
      if (response.ok) {
        location.assign(nextPath);
        return;
      }
      const result = await response.json();
      setError(typeof result.detail === "string" ? result.detail : "Could not sign in.");
    } catch {
      setError("Could not reach the account service.");
    } finally {
      setBusy(false);
    }
  }

  const alternate = signup ? "/login" : "/signup";
  return <main className="account-page account-split">
    <div className="account-form-column">
    <Link className="account-brand" href="/"><Workflow size={22} /> TraceForge</Link>
    <form className="panel login" onSubmit={submit}>
      <h1>{signup ? "Create your account" : "Sign in"}</h1>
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
      <button className="accent" disabled={busy}>{signup ? "Create account" : "Sign in"}</button>
      <Link href={`${alternate}?next=${encodeURIComponent(nextPath)}`}>
        {signup ? "Already have an account? Sign in" : "Create an account"}
      </Link>
    </form>
    </div>
    <section className="account-preview" aria-labelledby="account-preview-title">
      <h2 id="account-preview-title">Trace requests across services</h2>
      <p>Find the span that failed or took the longest.</p>
      <TraceRoutes />
    </section>
  </main>;
}
