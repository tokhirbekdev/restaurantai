"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";
import { API, apiFetch, readApiError } from "@/lib/api";

export default function ForgotPasswordPage() {
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setMessage("");
    const email = String(new FormData(event.currentTarget).get("email") || "").trim();
    try {
      const response = await apiFetch(`${API}/auth/password-reset/request`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email }),
      });
      if (!response.ok) throw await readApiError(response, "Could not request password reset.");
      setMessage("If an account exists for that email, password reset instructions will be sent.");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not request password reset."); }
    finally { setBusy(false); }
  }

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">ACCOUNT RECOVERY</div><h1>Reset password</h1><p className="page-subtitle">Enter the email on your RestaurantAI account. If it exists, we’ll send a one-time reset link.</p>
    <label className="field"><span>Email</span><input name="email" type="email" autoComplete="email" required maxLength={254} /></label>
    {message && <p role="status">{message}</p>}{error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy}>{busy ? "Sending…" : "Send reset link"}</button>
    <p className="auth-switch"><Link href="/login">Back to sign in</Link></p>
  </form></main>;
}
