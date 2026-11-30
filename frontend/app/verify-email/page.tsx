"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { API, apiFetch, readApiError } from "@/lib/api";

export default function VerifyEmailPage() {
  const router = useRouter();
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setToken(new URLSearchParams(window.location.search).get("token") || ""); }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const response = await apiFetch(`${API}/auth/email-verification/complete`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }),
      });
      if (!response.ok) throw await readApiError(response, "Could not verify this email.");
      router.replace("/");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not verify this email."); }
    finally { setBusy(false); }
  }

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">ACCOUNT VERIFICATION</div><h1>Verify your email</h1>
    <p className="page-subtitle">Confirm your email address to activate your RestaurantAI account.</p>
    <label className="field"><span>Verification token</span><input value={token} onChange={(event) => setToken(event.target.value)} minLength={32} maxLength={200} required /></label>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy}>{busy ? "Verifying…" : "Verify email"}</button>
  </form></main>;
}
