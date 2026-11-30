"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { API, apiFetch } from "@/lib/api";

export default function RegisterPage() {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [verificationPending, setVerificationPending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const values = Object.fromEntries(new FormData(event.currentTarget));
    try {
      const response = await apiFetch(`${API}/auth/register`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values) });
      if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(body.detail || "Could not create your account."); }
      if (response.status === 202) { setVerificationPending(true); return; }
      router.replace("/");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not create your account."); }
    finally { setBusy(false); }
  }

  if (verificationPending) return <main className="auth-page"><section className="auth-card"><Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">VERIFY YOUR EMAIL</div><h1>Check your inbox</h1><p className="page-subtitle">We sent a one-time verification link. Verify your email before signing in.</p><p className="auth-switch"><Link href="/login">Back to sign in</Link></p></section></main>;

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">GET STARTED</div><h1>Create your account</h1><p className="page-subtitle">Your account starts with its own workspace. Restaurant and campaign records stay scoped to your account.</p>
    <label className="field"><span>Full name</span><input name="full_name" autoComplete="name" maxLength={160} /></label>
    <label className="field"><span>Email</span><input name="email" type="email" autoComplete="email" required minLength={3} maxLength={254} /></label>
    <label className="field"><span>Password</span><input name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={1024} /></label>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy}>{busy ? "Creating account…" : "Create account"}</button>
    <p className="auth-switch">Already registered? <Link href="/login">Sign in</Link></p>
    <p className="auth-switch">Invited by a restaurant? <Link href="/accept-invitation">Accept your invitation and set up employee access</Link></p>
  </form></main>;
}
