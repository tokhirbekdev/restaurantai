"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { API, apiFetch, readApiError } from "@/lib/api";

export default function AcceptInvitationPage() {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [token, setToken] = useState("");

  useEffect(() => { setToken(new URLSearchParams(window.location.search).get("token") || ""); }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError("");
    const form = new FormData(event.currentTarget);
    const invitationToken = String(form.get("token") || "").trim();
    const password = String(form.get("password") || "");
    const body: { token: string; password?: string } = { token: invitationToken };
    if (password) body.password = password;
    try {
      const response = await apiFetch(`${API}/workforce/invitations/accept`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!response.ok) throw await readApiError(response, "Could not accept this invitation.");
      router.replace("/");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not accept this invitation."); }
    finally { setBusy(false); }
  }

  return <main className="auth-page"><form className="auth-card" onSubmit={submit}>
    <Link className="auth-brand" href="/">Restaurant<span>AI</span></Link><div className="eyebrow">RESTAURANT TEAM</div><h1>Accept invitation</h1>
    <p className="page-subtitle">Enter the one-time invitation token shared by your restaurant administrator. It expires after seven days.</p>
    <label className="field"><span>Invitation token</span><input name="token" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="one-time-code" minLength={32} maxLength={200} required /></label>
    <label className="field"><span>Password</span><input name="password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} /><small>Create your account password. If you already have a RestaurantAI account, enter its current password. Leave blank only if you are already signed into the matching account.</small></label>
    {error && <div className="inline-error" role="alert">{error}</div>}
    <button className="button-primary auth-submit" disabled={busy}>{busy ? "Accepting invitation…" : "Accept and open workspace"}</button>
    <p className="auth-switch">Already have an account? <Link href="/login">Sign in</Link></p>
  </form></main>;
}
