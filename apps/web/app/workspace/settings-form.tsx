"use client";

import { LogOut } from "lucide-react";
import { FormEvent, useState } from "react";

import PasswordInput from "../password-input";

export default function SettingsForm({ email, username, signingOut, onSignOut }: { email: string; username: string | null; signingOut: boolean; onSignOut: () => void }) {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setMessage("");
    setError("");
    if (values.get("new_password") !== values.get("confirm_password")) {
      setError("The new passwords don’t match.");
      return;
    }
    setBusy(true);
    try {
      const response = await fetch("/api/auth/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: values.get("current_password"), new_password: values.get("new_password") }),
      });
      if (response.ok) {
        form.reset();
        setMessage("Password updated. Other sessions have been signed out.");
        return;
      }
      const result = await response.json();
      setError(typeof result.detail === "string" ? result.detail : "Could not update your password.");
    } catch {
      setError("Could not reach the account service.");
    } finally {
      setBusy(false);
    }
  }

  return <>
    <section className="panel account-profile"><h2>Account</h2><dl><dt>Username</dt><dd>{username ?? "Not set"}</dd><dt>Email</dt><dd>{email}</dd></dl></section>
    <form className="panel login" onSubmit={changePassword}>
      <h2>Change password</h2>
      <label htmlFor="current-password">Current password</label>
      <PasswordInput id="current-password" name="current_password" autoComplete="current-password" maxLength={128} required />
      <label htmlFor="new-password">New password</label>
      <PasswordInput id="new-password" name="new_password" autoComplete="new-password" minLength={12} maxLength={128} required />
      <label htmlFor="confirm-password">Confirm new password</label>
      <PasswordInput id="confirm-password" name="confirm_password" autoComplete="new-password" minLength={12} maxLength={128} required />
      <small>Use at least 12 characters.</small>
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      <button className="accent" disabled={busy}>Change password</button>
    </form>
    <section className="panel">
      <h2>Session</h2>
      <button type="button" disabled={signingOut} onClick={onSignOut}><LogOut size={16} aria-hidden="true"/> Sign out</button>
    </section>
  </>;
}
