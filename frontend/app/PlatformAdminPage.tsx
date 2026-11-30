"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, Building2, RefreshCw, ShieldCheck, Users } from "lucide-react";
import { API, apiFetch, readApiError } from "@/lib/api";

type Overview = { users: number; active_users: number; restaurants: number; active_restaurants: number; campaigns: number; tasks: number; agent_executions: number };
type PlatformUser = { id: number; email: string; full_name: string; role: string; roles: string[]; is_active: boolean; email_verified: boolean };
type PlatformRestaurant = { id: number; name: string; status: string; owner_user_id: number | null; owner_email: string | null };
type PlatformActivity = { id: number; restaurant_id: number; restaurant_name: string; entity_type: string; entity_id: number; action: string; created_at: string; details: Record<string, unknown> };

export default function PlatformAdminPage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [users, setUsers] = useState<PlatformUser[]>([]);
  const [restaurants, setRestaurants] = useState<PlatformRestaurant[]>([]);
  const [activity, setActivity] = useState<PlatformActivity[]>([]);
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [ownerSelections, setOwnerSelections] = useState<Record<number, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [statsResponse, usersResponse, restaurantsResponse, activityResponse] = await Promise.all([
        apiFetch(`${API}/platform/overview`), apiFetch(`${API}/platform/users`), apiFetch(`${API}/platform/restaurants`), apiFetch(`${API}/platform/activity`),
      ]);
      const failed = [statsResponse, usersResponse, restaurantsResponse, activityResponse].find((response) => !response.ok);
      if (failed) throw await readApiError(failed, "Could not load platform administration data.");
      const [stats, userRows, restaurantRows, activityRows] = await Promise.all([
        statsResponse.json() as Promise<Overview>, usersResponse.json() as Promise<PlatformUser[]>, restaurantsResponse.json() as Promise<PlatformRestaurant[]>, activityResponse.json() as Promise<PlatformActivity[]>,
      ]);
      setOverview(stats); setUsers(userRows); setRestaurants(restaurantRows); setActivity(activityRows);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not load platform administration data."); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function setUserActive(user: PlatformUser) {
    setSavingId(user.id); setError(""); setNotice("");
    try {
      const response = await apiFetch(`${API}/platform/users/${user.id}/status`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ is_active: !user.is_active }),
      });
      if (!response.ok) throw await readApiError(response, "Could not update this account.");
      setNotice(`${user.email} was ${user.is_active ? "deactivated" : "activated"}.`);
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not update this account."); }
    finally { setSavingId(null); }
  }

  async function transferOwner(restaurant: PlatformRestaurant) {
    const ownerId = Number(ownerSelections[restaurant.id] || restaurant.owner_user_id || 0);
    if (!ownerId || ownerId === restaurant.owner_user_id) return;
    setSavingId(-restaurant.id); setError(""); setNotice("");
    try {
      const response = await apiFetch(`${API}/platform/restaurants/${restaurant.id}/owner`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ owner_user_id: ownerId }),
      });
      if (!response.ok) throw await readApiError(response, "Could not transfer restaurant ownership.");
      setNotice(`Restaurant ownership updated for ${restaurant.name}.`);
      setOwnerSelections((current) => { const next = { ...current }; delete next[restaurant.id]; return next; });
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not transfer restaurant ownership."); }
    finally { setSavingId(null); }
  }

  const cards = overview ? [
    { label: "Accounts", value: overview.users, icon: Users, detail: `${overview.active_users} active` },
    { label: "Restaurants", value: overview.restaurants, icon: Building2, detail: `${overview.active_restaurants} active` },
    { label: "Campaigns", value: overview.campaigns, icon: Activity, detail: "Across all workspaces" },
    { label: "AI executions", value: overview.agent_executions, icon: ShieldCheck, detail: `${overview.tasks} tasks recorded` },
  ] : [];

  return <div className="campaign-page">
    <div className="welcome-row"><div><div className="eyebrow">PLATFORM CONTROL <span className="eyebrow-dot" /> SUPER ADMIN</div><h1>Platform Admin</h1><p className="page-subtitle">Manage platform accounts and review restaurant workspaces.</p></div><button className="button-secondary" onClick={() => void load()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    {error && <div className="campaign-error" role="alert">{error}</div>}{notice && <div className="workforce-notice" role="status">{notice}</div>}
    {loading && !overview ? <div className="campaign-empty">Loading platform data…</div> : <>
      <div className="analytics-small-grid">{cards.map(({ label, value, icon: Icon, detail }) => <div className="panel analytics-small" key={label}><span>{label.toUpperCase()}</span><b>{value}</b><i>{detail}</i><Icon size={17} /></div>)}</div>
      <section className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">ACCOUNT DIRECTORY</span><h2>Users</h2><p>Role access is derived from platform status and restaurant memberships.</p></div></div>
        {users.length ? <div className="campaign-history-list">{users.map((account) => <article className="campaign-history-card" key={account.id}><div className="campaign-history-mark"><Users size={18} /></div><div className="campaign-history-main"><div className="campaign-history-title-row"><h3>{account.full_name || account.email}</h3><span className={`campaign-status-pill status-${account.is_active ? "completed" : "failed"}`}><i />{account.is_active ? "Active" : "Disabled"}</span></div><p>{account.email} · {account.roles.join(", ") || account.role} · {account.email_verified ? "Email verified" : "Email unverified"}</p></div><button className="button-secondary" disabled={savingId === account.id} onClick={() => void setUserActive(account)}>{savingId === account.id ? "Saving…" : account.is_active ? "Deactivate" : "Activate"}</button></article>)}</div> : <div className="campaign-empty">No accounts yet.</div>}
      </section>
      <section className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">TENANT DIRECTORY</span><h2>Restaurants</h2><p>Restaurant access is managed through owner records and scoped memberships.</p></div></div>
        {restaurants.length ? <div className="campaign-history-list">{restaurants.map((restaurant) => <article className="campaign-history-card" key={restaurant.id}><div className="campaign-history-mark"><Building2 size={18} /></div><div className="campaign-history-main"><div className="campaign-history-title-row"><h3>{restaurant.name}</h3><span className={`campaign-status-pill status-${restaurant.status}`}><i />{restaurant.status}</span></div><p>Owner: {restaurant.owner_email || "Unassigned"}</p></div><label className="sr-only" htmlFor={`owner-${restaurant.id}`}>Assign owner for {restaurant.name}</label><select id={`owner-${restaurant.id}`} value={ownerSelections[restaurant.id] ?? String(restaurant.owner_user_id ?? "")} onChange={(event) => setOwnerSelections((current) => ({ ...current, [restaurant.id]: event.target.value }))}><option value="" disabled>Select active verified owner</option>{users.filter((account) => account.is_active && account.email_verified).map((account) => <option key={account.id} value={account.id}>{account.full_name || account.email} · {account.email}</option>)}</select><button className="button-secondary" disabled={savingId === -restaurant.id || !ownerSelections[restaurant.id] || Number(ownerSelections[restaurant.id]) === restaurant.owner_user_id} onClick={() => void transferOwner(restaurant)}>{savingId === -restaurant.id ? "Saving…" : "Transfer owner"}</button></article>)}</div> : <div className="campaign-empty">No restaurants yet.</div>}
      </section>
      <section className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">PLATFORM ACTIVITY</span><h2>Recent activity</h2><p>Latest recorded workforce actions across restaurant workspaces.</p></div></div>
        {activity.length ? <div className="campaign-history-list">{activity.map((entry) => <article className="campaign-history-card" key={entry.id}><div className="campaign-history-mark"><Activity size={18} /></div><div className="campaign-history-main"><h3>{entry.action.replaceAll("_", " ")}</h3><p>{entry.restaurant_name} · {entry.entity_type} #{entry.entity_id}</p></div><time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString()}</time></article>)}</div> : <div className="campaign-empty">No platform activity recorded yet.</div>}
      </section>
    </>}
  </div>;
}
