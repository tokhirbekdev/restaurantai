"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { API, apiFetch } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const values = Object.fromEntries(new FormData(event.currentTarget));
    try {
      const response = await apiFetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values) });
      if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || "Could not sign in."); }
      router.replace("/");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not sign in."); }
    finally { setBusy(false); }
  }

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">WELCOME BACK</div><h1>Sign in</h1><p className="page-subtitle">Sign in to continue to the marketing workspace.</p>
    <label className="field"><span>Email</span><input name="email" type="email" autoComplete="email" required maxLength={254} /></label>
    <label className="field"><span>Password</span><input name="password" type="password" autoComplete="current-password" required minLength={12} maxLength={1024} /></label>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
    <p className="auth-switch"><Link href="/forgot-password">Forgot password?</Link></p>
    <p className="auth-switch">Have an employee invitation? <Link href="/accept-invitation">Accept invitation</Link></p>
    <p className="auth-switch">New to RestaurantAI? <Link href="/register">Create an account</Link></p>
  </form></main>;
}
