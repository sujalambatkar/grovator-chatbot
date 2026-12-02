"use client";
import { useState } from "react";
import s from "./login.module.css";

interface Props {
  onLogin: (email: string, password: string) => Promise<void>;
  title?: string;
}

/** Dark, centred sign-in form in the same look as the chat. Errors are shown in words, the password field can be revealed. */
export function LoginScreen({ onLogin, title = "Grokie" }: Props) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !email.trim() || !password) return;
    setBusy(true); setError(null);
    try {
      await onLogin(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in.");
      setBusy(false);
    }
  };

  return (
    <main className={s.page}>
      <form className={s.card} onSubmit={submit} data-testid="login-form" noValidate>
        <span className={s.logo} aria-hidden="true">G</span>
        <h1 className={s.title}>Sign in to {title}</h1>
        <p className={s.sub}>Your friendly guide to Grovator sensors, kits and projects.</p>

        <label className={s.label} htmlFor="login-email">Email</label>
        <input id="login-email" className={s.input} type="email" autoComplete="username" inputMode="email" placeholder="you@example.com"
          value={email} onChange={(e) => setEmail(e.target.value)} autoFocus data-testid="login-email" />

        <label className={s.label} htmlFor="login-password">Password</label>
        <div className={s.pwRow}>
          <input id="login-password" className={s.input} type={show ? "text" : "password"} autoComplete="current-password" placeholder="Your password"
            value={password} onChange={(e) => setPassword(e.target.value)} data-testid="login-password" />
          <button type="button" className={s.reveal} onClick={() => setShow((v) => !v)} aria-pressed={show} aria-label={show ? "Hide password" : "Show password"}>{show ? "Hide" : "Show"}</button>
        </div>

        {error && <p className={s.error} role="alert" data-testid="login-error">{error}</p>}
        <button type="submit" className={s.submit} disabled={busy || !email.trim() || !password} data-testid="login-submit">{busy ? "Signing in…" : "Sign in"}</button>
      </form>
      <p className={s.foot}>{title} can make mistakes. Check important things with your teacher.</p>
    </main>
  );
}
