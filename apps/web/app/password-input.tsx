"use client";

import { Eye, EyeOff, LockKeyhole } from "lucide-react";
import { useState, type ComponentPropsWithoutRef } from "react";

export default function PasswordInput(props: Omit<ComponentPropsWithoutRef<"input">, "type">) {
  const [visible, setVisible] = useState(false);
  return <div className="account-field account-field-password">
    <LockKeyhole className="account-field-icon" size={17} aria-hidden="true" />
    <input {...props} type={visible ? "text" : "password"} spellCheck={false} autoCapitalize="none" />
    <button type="button" className="password-visibility" aria-controls={props.id}
      aria-label={visible ? "Hide password" : "Show password"} onClick={() => setVisible(value => !value)}>
      {visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
    </button>
  </div>;
}
