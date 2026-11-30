"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { API, apiFetch, readApiError } from "@/lib/api";

export default function ResetPasswordPage() {
  const router = useRouter();
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setToken(new URLSearchParams(window.location.search).get("token") || ""); }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const form = new FormData(event.currentTarget);
    const password = String(form.get("password") || "");
    const confirmation = String(form.get("confirm_password") || "");
    if (password !== confirmation) { setError("Passwords do not match."); setBusy(false); return; }
    try {
      const response = await apiFetch(`${API}/auth/password-reset/complete`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, new_password: password }),
      });
      if (!response.ok) throw await readApiError(response, "Could not reset your password.");
      router.replace("/login");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not reset your password."); }
    finally { setBusy(false); }
  }

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">ACCOUNT RECOVERY</div><h1>Choose a new password</h1>
    <p className="page-subtitle">Reset links expire after 30 minutes and can only be used once.</p>
    <label className="field"><span>New password</span><input name="password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} required /></label>
    <label className="field"><span>Confirm new password</span><input name="confirm_password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} required /></label>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy || token.length < 32}>{busy ? "Updating password…" : "Set new password"}</button>
    {!token && <p className="inline-error" role="alert">The reset token is missing. Request a new link.</p>}
    <p className="auth-switch"><Link href="/forgot-password">Request another reset link</Link></p>
  </form></main>;
}
