"use client";

import { notifySessionChange } from "../session-events";
import { apiRequest } from "../api-request";

import { Mail, UserRound } from "lucide-react";
import { FormEvent, useState } from "react";

import PasswordInput from "../password-input";

export default function SettingsForm({ email, username }: { email: string; username: string | null }) {
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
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
      const response = await apiRequest("auth/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: values.get("current_password"), new_password: values.get("new_password") }),
      }, 30_000);
      if (response.ok) {
        notifySessionChange();
        form.reset();
        setEditing(false);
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

  return <div className="account-settings">
    <section className="settings-section" aria-labelledby="account-heading">
      <h2 id="account-heading">Account</h2>
      <div className="settings-profile">
        <span className="settings-profile-icon"><UserRound size={22} aria-hidden="true" /></span>
        <div>
          {username && <p className="settings-profile-name">{username}</p>}
          <p className="settings-profile-email"><Mail size={16} aria-hidden="true" />{email}</p>
        </div>
      </div>
    </section>
    <section className="settings-section">
      <h2>Security</h2>
      <p>Change the password you use to log in. Other sessions will be signed out.</p>
      {message && <p role="status">{message}</p>}
      {!editing ? <button onClick={() => { setEditing(true); setMessage(""); }}>Change password</button> :
      <form className="login" onSubmit={changePassword}>
      <label htmlFor="current-password">Current password</label>
      <PasswordInput id="current-password" name="current_password" autoComplete="current-password" maxLength={128} required />
      <label htmlFor="new-password">New password</label>
      <PasswordInput id="new-password" name="new_password" autoComplete="new-password" minLength={12} maxLength={128} required />
      <label htmlFor="confirm-password">Confirm new password</label>
      <PasswordInput id="confirm-password" name="confirm_password" autoComplete="new-password" minLength={12} maxLength={128} required />
      <small>Use at least 12 characters.</small>
      {error && <p role="alert">{error}</p>}
      <div className="controls">
        <button type="button" disabled={busy} onClick={() => { setEditing(false); setError(""); }}>Cancel</button>
        <button className="accent" disabled={busy}>{busy ? "Saving…" : "Save password"}</button>
      </div>
      </form>}
    </section>
  </div>;
}
