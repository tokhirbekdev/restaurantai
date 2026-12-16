"use client";

import { useEffect, useId, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { API, API_HEALTH, apiFetch, readApiError, readApiJson } from "@/lib/api";
import { AgentManagementPage, EmployeeManagementPage, WorkforceTasksPage } from "./WorkforcePages";
import PlatformAdminPage from "./PlatformAdminPage";
import {
  ArrowLeft, ArrowRight, ArrowUpRight, Bell, CalendarDays, CalendarCheck,
  Check, ChevronRight, CircleHelp, ClipboardCheck,
  Compass, FileText, Globe2, Instagram, LayoutDashboard, LoaderCircle,
  MapPin, Megaphone, Menu, MoreHorizontal, Plus, Search, Settings, MessageCircle,
  ShieldCheck, Sparkles, Store, Target, Trash2, TrendingUp, Users, WandSparkles, X, QrCode, MessageSquare, Share2,
} from "lucide-react";

type Restaurant = {
  id: number; name: string; restaurant_type: string; description: string; location: string;
  address: string; phone: string; email: string; gallery_urls: string[]; opening_hours: Record<string, string>; status: string; logo_url: string; cover_url: string;
  website: string; social_links: Record<string, string>; preferred_language: string;
  target_audience: string; brand_tone: string; marketing_goals: string[]; created_at: string;
};
type RestaurantDraft = Omit<Restaurant, "id" | "created_at">;
type Summary = { total_restaurants: number; total_menu_items: number; total_social_drafts: number; social_connection_status: Record<string,string>; total_campaigns: number; active_campaigns: number; awaiting_approval: number | null; approval_rate: number | null; campaigns_this_month: number; campaign_growth: number | null; campaign_activity: { date: string; campaigns: number }[]; activity: { id: number; kind: string; title: string; restaurant: string; time: string }[] };
type Section = "Platform Admin" | "Overview" | "Restaurants" | "Menus" | "Menu AI" | "Restaurant Assistant" | "QR Menu" | "AI Agents" | "Employees" | "Tasks" | "Campaigns" | "Approvals" | "Content Studio" | "Social Media" | "Analytics" | "Reports" | "Reviews" | "Reservations" | "Integrations" | "Settings";

const nav: { label: Section; icon: typeof LayoutDashboard; group: string }[] = [
  { label: "Platform Admin", icon: ShieldCheck, group: "PLATFORM" },
  { label: "Overview", icon: LayoutDashboard, group: "WORKSPACE" },
  { label: "Restaurants", icon: Store, group: "WORKSPACE" },
  { label: "Menus", icon: Menu, group: "WORKSPACE" },
  { label: "Menu AI", icon: WandSparkles, group: "WORKSPACE" },
  { label: "Restaurant Assistant", icon: MessageCircle, group: "WORKSPACE" },
  { label: "QR Menu", icon: QrCode, group: "WORKSPACE" },
  { label: "AI Agents", icon: Sparkles, group: "AI WORKSPACE" },
  { label: "Employees", icon: Users, group: "PEOPLE & WORKFORCE" },
  { label: "Tasks", icon: ClipboardCheck, group: "PEOPLE & WORKFORCE" },
  { label: "Campaigns", icon: Megaphone, group: "AI WORKSPACE" },
  { label: "Approvals", icon: ClipboardCheck, group: "AI WORKSPACE" },
  { label: "Content Studio", icon: WandSparkles, group: "AI WORKSPACE" },
  { label: "Social Media", icon: Share2, group: "ENGAGEMENT" },
  { label: "Reviews", icon: MessageSquare, group: "ENGAGEMENT" },
  { label: "Reservations", icon: CalendarCheck, group: "ENGAGEMENT" },
  { label: "Analytics", icon: TrendingUp, group: "INSIGHTS" },
  { label: "Reports", icon: FileText, group: "INSIGHTS" },
  { label: "Integrations", icon: Globe2, group: "ADMINISTRATION" },
  { label: "Settings", icon: Settings, group: "ADMINISTRATION" },
];
const agentList = [
  { name: "Marketing Strategist", role: "Restaurant positioning, audiences and channel plans", initials: "MS", color: "amber", state: "Ready" },
  { name: "Content Creator", role: "Multilingual social captions and hashtags", initials: "CC", color: "pink", state: "Ready" },
  { name: "Designer", role: "Visual concepts and image prompts", initials: "DE", color: "blue", state: "Prompt only" },
  { name: "SEO Specialist", role: "Local search metadata and recommendations", initials: "SE", color: "green", state: "Ready" },
  { name: "Social Media Manager", role: "Draft content calendar and cadence", initials: "SM", color: "orange", state: "Drafts only" },
  { name: "Campaign Manager", role: "Budget-aware campaign milestones", initials: "CM", color: "violet", state: "Ready" },
  { name: "Data Analyst", role: "Verified workspace data and limitations", initials: "DA", color: "cyan", state: "Database only" },
  { name: "Quality Assurance", role: "Content relevance, accuracy and brand review", initials: "QA", color: "slate", state: "Ready" },
];
const defaultDraft: RestaurantDraft = { name: "", restaurant_type: "Restaurant", description: "", location: "", address: "", phone: "", email: "", gallery_urls: [], opening_hours: {}, status: "active", logo_url: "", cover_url: "", website: "", social_links: { instagram: "", facebook: "", tiktok: "" }, preferred_language: "English", target_audience: "", brand_tone: "", marketing_goals: [] };
const goals = ["Grow local awareness", "Increase weekday visits", "Launch seasonal menu", "Build social following", "Grow online engagement", "Improve repeat visits"];

function initials(name: string) { return name.split(/\s+/).map((word) => word[0]).join("").slice(0, 2).toUpperCase(); }
function currency(value: string) { return value.replace(/^https?:\/\//, ""); }
function apiErrorMessage(detail: unknown, fallback: string) {
  if (typeof detail === "string") return detail;
  if (!detail || typeof detail !== "object") return fallback;
  const body = detail as { message?: unknown; diagnostic?: { message?: unknown } };
  const message = typeof body.message === "string" ? body.message : fallback;
  const diagnostic = typeof body.diagnostic?.message === "string" ? body.diagnostic.message : "";
  return diagnostic && diagnostic !== message ? `${message} (${diagnostic})` : message;
}
function socialUrl(name: string, value: string) {
  if (/^https?:\/\//i.test(value)) return value;
  if (/^(www\.)?[a-z0-9-]+\.[a-z]{2,}(\/|$)/i.test(value.trim())) return `https://${value.trim()}`;
  const host = ({ instagram: "instagram.com", facebook: "facebook.com", tiktok: "tiktok.com" } as Record<string, string>)[name.toLowerCase()];
  const path = value.trim().replace(/^@/, "");
  return `https://${host || ""}${path.includes(".") && !host ? path : `/${path}`}`;
}

export default function Dashboard() {
  const router = useRouter();
  const [currentUser, setCurrentUser] = useState<{ id: number; email: string; full_name: string; role: string; roles: string[] } | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState("");
  const [authRetry, setAuthRetry] = useState(0);
  const [section, setSection] = useState<Section>(() => typeof window !== "undefined" && new URLSearchParams(window.location.search).get("section") === "Social Media" ? "Social Media" : "Overview");
  const [workforceOnly, setWorkforceOnly] = useState(false);
  const [workforcePermissions, setWorkforcePermissions] = useState<string[]>([]);
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [busy, setBusy] = useState(true);
  const [today, setToday] = useState("");
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [modal, setModal] = useState<"create" | "edit" | "view" | "delete" | null>(null);
  const [selected, setSelected] = useState<Restaurant | null>(null);
  const [draft, setDraft] = useState<RestaurantDraft>(defaultDraft);
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [coverFile, setCoverFile] = useState<File | null>(null);
  const [imagePreviews, setImagePreviews] = useState<{logo: string; cover: string}>({logo: "", cover: ""});
  const [saving, setSaving] = useState(false);
  const [dialogError, setDialogError] = useState("");
  const [mobileNav, setMobileNav] = useState(false);
  const [toast, setToast] = useState("");
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileError, setProfileError] = useState("");
  const [restaurantType, setRestaurantType] = useState("All types");
  const [restaurantSort, setRestaurantSort] = useState("name");
  const [noticeOpen, setNoticeOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);

  async function loadData() {
    setBusy(true); setError("");
    try {
      const workspaceRequest = async (url: string) => {
        try {
          return await apiFetch(url);
        } catch (reason) {
          if (!(reason instanceof TypeError)) throw reason;
          const requestPath = new URL(url, window.location.origin).pathname;
          let healthMessage = `health check ${API_HEALTH} also failed`;
          try {
            const health = await apiFetch(API_HEALTH);
            healthMessage = health.ok
              ? `backend health is OK at ${API_HEALTH}; check API routing and CORS for ${requestPath}`
              : `backend health returned HTTP ${health.status} at ${API_HEALTH}`;
          } catch { /* Keep the health probe failure in the actionable message. */ }
          throw new Error(`Workspace request ${requestPath} could not be reached; ${healthMessage}.`);
        }
      };
      const [r, s] = await Promise.all([workspaceRequest(`${API}/restaurants`), workspaceRequest(`${API}/dashboard/summary`)]);
      const failed = [r, s].find((response) => !response.ok);
      if (failed) throw new Error(`The workspace API returned HTTP ${failed.status}.`);
      const restaurantRows = await r.json() as Restaurant[];
      setRestaurants(restaurantRows); setSummary(await s.json());
      const contexts = await Promise.all(restaurantRows.map(async (restaurant) => {
        try {
          const response = await apiFetch(`${API}/workforce/context?restaurant_id=${restaurant.id}`);
          return response.ok ? await response.json() as { role: string; permissions: string[] } : null;
        } catch { return null; }
      }));
      const access = contexts.filter((context): context is { role: string; permissions: string[] } => context !== null);
      if (access.length > 0 && !access.some((context) => context.role === "business_owner")) {
        const permissions = [...new Set(access.flatMap((context) => context.permissions || []))];
        const allowed: Section[] = ["Overview"];
        const permissionBySection: Partial<Record<Section, string>> = {
          Restaurants: "restaurants.view", Menus: "menus.view", "Menu AI": "ai.execute", "Restaurant Assistant": "ai.execute",
          "QR Menu": "menus.view", "AI Agents": "agents.view", Employees: "employees.view", Tasks: "tasks.view",
          Campaigns: "campaigns.view", Approvals: "campaigns.approve", "Content Studio": "campaigns.view",
          "Social Media": "social.view", Analytics: "reports.view", Reports: "reports.view", Reviews: "operations.view",
          Reservations: "operations.view", Integrations: "social.manage",
        };
        for (const [label, permission] of Object.entries(permissionBySection)) if (permissions.includes(permission)) allowed.push(label as Section);
        setWorkforceOnly(true);
        setWorkforcePermissions(permissions);
        setSection((current) => allowed.includes(current) ? current : "Overview");
      } else {
        setWorkforceOnly(false);
        setWorkforcePermissions([]);
      }
    } catch (reason) {
      setError(reason instanceof TypeError
        ? `Unable to reach the RestaurantAI API at ${API}. Check the backend address and refresh.`
        : reason instanceof Error ? reason.message : "Could not load workspace data.");
    }
    finally { setBusy(false); }
  }
  useEffect(() => {
    setToday(new Intl.DateTimeFormat("en", { weekday: "short", day: "numeric", month: "short", year: "numeric" }).format(new Date()));
    const params = new URLSearchParams(window.location.search);
    const metaError = params.get("meta_error");
    const metaErrorMessages: Record<string, string> = {
      authorization_cancelled: "Meta authorization was cancelled.",
      missing_code: "Meta did not complete authorization. Try again.",
      invalid_state: "This Meta authorization link expired or was already used. Start again.",
      access_denied: "Your social management access changed. Ask an administrator for access and try again.",
      connection_failed: "Meta could not finish connecting. Check the selected Instagram or Facebook login configuration, then try again.",
    };
    const safeUnknownMetaError = metaError && /^[A-Za-z0-9_.-]{1,64}$/.test(metaError) ? metaError : "";
    const callback = (metaError ? metaErrorMessages[metaError] || (safeUnknownMetaError
      ? `Instagram connection failed (${safeUnknownMetaError}). Check backend callback logs and try again.`
      : "Meta could not complete the connection. Try again.") : "") || (params.has("instagram_connected") ? "Instagram connected successfully." : params.has("meta_connected") ? "Meta account connected successfully." : "");
    if (callback) {
      setToast(callback);
      window.setTimeout(() => setToast(""), 5000);
      for (const key of ["meta_error", "instagram_connected", "meta_connected"]) params.delete(key);
      const query = params.toString();
      window.history.replaceState({}, "", `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`);
    }
    const onUnauthorized = () => router.replace("/login");
    window.addEventListener("restaurantai:unauthorized", onUnauthorized);
    setAuthLoading(true);
    setAuthError("");
    void apiFetch(`${API}/auth/me`).then(async (response) => {
      if (response.status === 401) { router.replace("/login"); return; }
      if (!response.ok) {
        setAuthError(`The RestaurantAI backend returned HTTP ${response.status} while checking your session.`);
        return;
      }
      const user = await response.json() as { id: number; email: string; full_name: string; role: string; roles: string[] };
      setCurrentUser(user);
      if (user.role === "SUPER_ADMIN") setSection("Platform Admin");
      await loadData();
    }).catch((reason: unknown) => {
      setAuthError(reason instanceof TypeError
        ? `Unable to reach the RestaurantAI backend at ${API}. Start FastAPI at http://127.0.0.1:8000, then retry.`
        : reason instanceof Error ? reason.message : "Could not check your session.");
    }).finally(() => setAuthLoading(false));
    return () => window.removeEventListener("restaurantai:unauthorized", onUnauthorized);
  }, [router, authRetry]);

  async function logout() {
    try {
      const response = await apiFetch(`${API}/auth/logout`, { method: "POST" });
      if (!response.ok) setError("Could not confirm sign out with the server. The session may remain active.");
    } catch { setError("Could not reach the server to confirm sign out. The session may remain active."); }
    finally { router.replace("/login"); }
  }

  const filteredRestaurants = useMemo(() => restaurants.filter((r) => `${r.name} ${r.restaurant_type} ${r.location} ${r.description}`.toLowerCase().includes(query.toLowerCase()) && (restaurantType === "All types" || r.restaurant_type === restaurantType)).sort((a,b)=>restaurantSort==="name"?a.name.localeCompare(b.name):restaurantSort==="type"?a.restaurant_type.localeCompare(b.restaurant_type):b.id-a.id), [restaurants, query, restaurantType, restaurantSort]);
  const visibleNav = useMemo(() => {
    if (currentUser?.role === "SUPER_ADMIN") return nav.filter((item) => item.label === "Platform Admin" || item.label === "Settings");
    if (!workforceOnly) return nav.filter((item) => item.label !== "Platform Admin");
    const permissionBySection: Partial<Record<Section, string>> = {
      Restaurants: "restaurants.view", Menus: "menus.view", "Menu AI": "ai.execute", "Restaurant Assistant": "ai.execute",
      "QR Menu": "menus.view", "AI Agents": "agents.view", Employees: "employees.view", Tasks: "tasks.view",
      Campaigns: "campaigns.view", Approvals: "campaigns.approve", "Content Studio": "campaigns.view",
      "Social Media": "social.view", Analytics: "reports.view", Reports: "reports.view", Reviews: "operations.view",
      Reservations: "operations.view", Integrations: "social.manage",
    };
    return nav.filter((item) => item.label === "Overview" || item.label === "Settings" || Boolean(permissionBySection[item.label] && workforcePermissions.includes(permissionBySection[item.label]!)));
  }, [currentUser?.role, workforceOnly, workforcePermissions]);
  function notify(message: string) { setToast(message); window.setTimeout(() => setToast(""), 3000); }
  function beginCreate() { setSelected(null); setLogoFile(null); setCoverFile(null); setImagePreviews({logo:"",cover:""}); setDraft({ ...defaultDraft, social_links: { ...defaultDraft.social_links } }); setModal("create"); }
  function beginEdit(r: Restaurant) { setSelected(r); setLogoFile(null); setCoverFile(null); setImagePreviews({logo:"",cover:""}); setDraft({ ...defaultDraft, ...r, social_links: { instagram: r.social_links?.instagram || "", facebook: r.social_links?.facebook || "", tiktok: r.social_links?.tiktok || "" } }); setModal("edit"); }
  async function openRestaurant(r: Restaurant) {
    setSelected(r); setModal("view"); setProfileBusy(true); setProfileError("");
    try {
      const response = await apiFetch(`${API}/restaurants/${r.id}`);
      if (response.status === 404) throw new Error("This restaurant profile no longer exists.");
      if (!response.ok) throw new Error("Could not load this restaurant profile.");
      setSelected(await response.json());
    } catch (e) { setProfileError(e instanceof Error ? e.message : "Could not load this restaurant profile."); }
    finally { setProfileBusy(false); }
  }
  async function saveRestaurant(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError("");
    const body = { ...draft, social_links: Object.fromEntries(Object.entries(draft.social_links).filter(([, value]) => value.trim())) };
    try {
      const response = await apiFetch(selected && modal === "edit" ? `${API}/restaurants/${selected.id}` : `${API}/restaurants`, { method: selected && modal === "edit" ? "PUT" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!response.ok) { const detail = await response.json(); throw new Error(detail.detail?.[0]?.msg || detail.detail || "Could not save restaurant."); }
      const saved = await response.json() as Restaurant;
      const backendBase = API.replace(/\/api\/v1\/?$/, "");
      for (const [kind, file] of [["logo", logoFile], ["cover", coverFile]] as const) {
        if (!file) continue;
        const data = new FormData(); data.append("file", file);
        const uploaded = await apiFetch(`${API}/restaurants/${saved.id}/images?kind=${kind}`, { method: "POST", body: data });
        if (!uploaded.ok) throw new Error((await uploaded.json()).detail || `Could not upload ${kind}.`);
        const asset = await uploaded.json(); body[kind === "logo" ? "logo_url" : "cover_url"] = `${backendBase}${asset.url}`;
      }
      if (logoFile || coverFile) {
        const updated = await apiFetch(`${API}/restaurants/${saved.id}`, { method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body) });
        if (!updated.ok) throw new Error("Images uploaded, but the restaurant profile could not be updated.");
      }
      await loadData(); setModal(null); notify(selected ? "Restaurant profile updated" : "Restaurant added to your workspace");
    } catch (e) { setError(e instanceof Error ? e.message : "Could not save restaurant."); }
    finally { setSaving(false); }
  }
  async function deleteRestaurant() {
    if (!selected) return; setSaving(true); setDialogError("");
    try { const response = await apiFetch(`${API}/restaurants/${selected.id}`, { method: "DELETE" }); if (!response.ok) throw new Error("Could not delete this restaurant."); await loadData(); setModal(null); notify("Restaurant deleted"); }
    catch (e) { setDialogError(e instanceof Error ? e.message : "Could not delete restaurant."); }
    finally { setSaving(false); }
  }
  async function addSamples() { setSaving(true); setError(""); try { const res=await apiFetch(`${API}/restaurants/sample-data`,{method:"POST"}); if(!res.ok) throw new Error("Could not add sample restaurants."); await loadData(); notify("Sample restaurants and menus added"); } catch(e) { setError(e instanceof Error?e.message:"Could not add sample data."); } finally { setSaving(false); } }
  function changeGoal(goal: string) { setDraft((d) => ({ ...d, marketing_goals: d.marketing_goals.includes(goal) ? d.marketing_goals.filter((g) => g !== goal) : [...d.marketing_goals, goal] })); }

  if (authLoading) return <main className="auth-page"><div className="auth-card">Checking your session…</div></main>;
  if (authError) return <main className="auth-page"><section className="auth-card"><div className="eyebrow">BACKEND CONNECTION</div><h1>Can’t load your workspace</h1><p className="page-subtitle" role="alert">{authError}</p><button className="button-primary auth-submit" onClick={() => setAuthRetry((attempt) => attempt + 1)}>Retry connection</button><button className="button-secondary auth-submit" onClick={() => router.replace("/login")}>Go to sign in</button></section></main>;

  return <main className="app-shell">
    {mobileNav && <button className="mobile-scrim" aria-label="Close menu" onClick={() => setMobileNav(false)} />}
    <aside className={`sidebar ${mobileNav ? "sidebar-open" : ""}`}>
      <div className="brand"><div className="brand-symbol"><Sparkles size={17} strokeWidth={2.1} /></div><span>restaurant<span className="brand-ai">ai</span></span><button className="icon-button mobile-close" onClick={() => setMobileNav(false)} aria-label="Close navigation"><X size={18} /></button></div>
      <div className="workspace-switch" aria-label={workforceOnly ? "Restaurant team workspace" : "Personal workspace"}><div className="workspace-mark">{initials(currentUser?.email || "U")[0]}</div><span className="workspace-copy"><b>{currentUser?.email.split("@")[0] || "Your workspace"}</b><small>{workforceOnly ? "Restaurant team" : "Personal workspace"}</small></span></div>
      <nav className="main-nav" aria-label="Main navigation">
        {visibleNav.map((item, index) => { const Icon = item.icon; const prev = visibleNav[index - 1]; return <div key={item.label}>{item.group && item.group !== prev?.group && <div className="nav-group-label">{item.group}</div>}<button onClick={() => { setSection(item.label); setMobileNav(false); }} className={`nav-link ${section === item.label ? "active" : ""}`}><Icon size={17} strokeWidth={1.75} /><span>{item.label}</span></button></div>; })}
      </nav>
      <div className="sidebar-bottom">{workforceOnly ? <div className="usage-card"><div className="usage-heading"><span>Team workspace</span><span>Active</span></div><p>Your access is limited to assigned restaurant workforce tools.</p></div> : <div className="usage-card"><div className="usage-heading"><span>Workspace activity</span><span>{summary?.total_campaigns ?? "—"}</span></div><p>{summary?.awaiting_approval ?? 0} campaign{summary?.awaiting_approval === 1 ? "" : "s"} awaiting review</p><button onClick={() => setSection("Campaigns")}>View campaigns <ArrowUpRight size={13} /></button></div>}<div className="help-link" aria-label="Help and support coming soon"><CircleHelp size={17} /> Help & support <span className="coming-soon">Coming soon</span></div><button className="profile-row account-profile-button" onClick={() => setAccountOpen(true)}><div className="profile-avatar">{initials(currentUser?.email || "User")}</div><div className="profile-copy"><b>{currentUser?.email}</b><small>Signed in</small></div><MoreHorizontal size={18} /></button></div>
    </aside>
    <section className="main-area">
      <header className="topbar"><button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMobileNav(true)}><Menu size={20} /></button><div className="breadcrumb">Workspace <ChevronRight size={13} /><span>{section}</span></div><div className="topbar-actions"><div className="topbar-date"><CalendarDays size={15} /><span>{today || " "}</span></div><button className="icon-button notification-button" aria-label="Notifications" title="Notifications" onClick={() => setNoticeOpen(true)}><Bell size={17} /><i /></button><button className="topbar-avatar account-avatar-button" aria-label="Open account profile" onClick={() => setAccountOpen(true)}>{initials(currentUser?.email || "User")}</button></div></header>
      <div className="page-content">
        {error && <div className="error-banner"><span>{error}</span><button onClick={() => { setError(""); void loadData(); }}>Retry</button></div>}
        {section === "Platform Admin" && currentUser?.role === "SUPER_ADMIN" && <PlatformAdminPage />}
        {section === "Overview" && (workforceOnly ? <WorkforceDashboard role={currentUser?.role || "EMPLOYEE"} userName={currentUser?.full_name || currentUser?.email.split("@")[0] || "there"} restaurants={restaurants} permissions={workforcePermissions} onTasks={() => setSection("Tasks")} onEmployees={() => setSection("Employees")} onAgents={() => setSection("AI Agents")} onReports={() => setSection("Reports")} /> : <Overview summary={summary} restaurants={restaurants} busy={busy} userName={currentUser?.full_name || currentUser?.email.split("@")[0] || "there"} onAdd={beginCreate} onBrowse={() => setSection("Restaurants")} onAgents={() => setSection("AI Agents")} onCampaigns={() => setSection("Campaigns")} onSocial={() => setSection("Social Media")} onView={openRestaurant} />)}
        {section === "Restaurants" && <RestaurantsPage restaurants={filteredRestaurants} restaurantTypes={[...new Set(restaurants.map((r) => r.restaurant_type))].sort()} query={query} setQuery={setQuery} restaurantType={restaurantType} setRestaurantType={setRestaurantType} sort={restaurantSort} setSort={setRestaurantSort} onAdd={beginCreate} onSamples={()=>void addSamples()} onView={openRestaurant} onEdit={beginEdit} onDelete={(r) => { setSelected(r); setError(""); setDialogError(""); setModal("delete"); }} busy={busy} />}
        {section === "Menus" && <WorkspaceRecords section="Menus" restaurants={restaurants} />}
        {section === "Menu AI" && <MenuAIPage restaurants={restaurants} />}
        {section === "Restaurant Assistant" && <RestaurantAssistantPage restaurants={restaurants} />}
        {section === "QR Menu" && <WorkspaceRecords section="QR Menu" restaurants={restaurants} />}
        {section === "AI Agents" && <><AgentManagementPage restaurants={restaurants} />{!workforceOnly && <AgentWorkflowRunner />}</>}
        {section === "Employees" && <EmployeeManagementPage restaurants={restaurants} />}
        {section === "Tasks" && <WorkforceTasksPage restaurants={restaurants} />}
        {section === "Campaigns" && <CampaignsPage onMutation={() => { void loadData(); }} />}
        {section === "Approvals" && <ApprovalsPage />}
        {section === "Content Studio" && <ContentStudioPage />}
        {section === "Social Media" && <SocialMediaPage />}
        {section === "Integrations" && <IntegrationsPage />}
        {section === "Analytics" && <AnalyticsPage />}
        {section === "Reviews" && <ReviewsPage restaurants={restaurants} />}
        {section === "Reservations" && <ReservationsPage restaurants={restaurants} />}
        {section === "Reports" && <ReportsPage />}
        {section === "Settings" && <SettingsPage email={currentUser?.email || ""} fullName={currentUser?.full_name || ""} role={currentUser?.role || ""} onLogout={() => void logout()} />}
      </div>
    </section>
    {modal && <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setModal(null); }}>
    {modal === "delete" ? <div className="confirm-dialog"><button className="modal-x" onClick={() => setModal(null)} aria-label="Close"><X size={18} /></button><div className="delete-icon"><Trash2 size={20} /></div><h2>Delete this restaurant?</h2><p><b>{selected?.name}</b> and its profile will be removed from your workspace. This can’t be undone.</p>{dialogError && <div className="inline-error">{dialogError}</div>}<div className="dialog-actions"><button className="button-secondary" onClick={() => setModal(null)}>Keep restaurant</button><button className="button-danger" onClick={deleteRestaurant} disabled={saving}>{saving ? "Deleting…" : "Delete restaurant"}</button></div></div>
      : modal === "view" && selected ? profileBusy ? <div className="profile-modal profile-state"><LoaderCircle className="spin" size={24} /><span>Loading restaurant profile…</span></div> : profileError ? <div className="profile-modal profile-state"><div className="inline-error">{profileError}</div><button className="button-secondary" onClick={() => setModal(null)}>Back to restaurants</button></div> : <RestaurantProfile restaurant={selected} onClose={() => setModal(null)} onEdit={() => beginEdit(selected)} />
      : <form className="restaurant-modal" onSubmit={saveRestaurant}><div className="modal-head"><div><div className="eyebrow">RESTAURANT PROFILE</div><h2>{modal === "edit" ? "Edit restaurant" : "Add a restaurant"}</h2><p>Shape the context behind every campaign.</p></div><button type="button" className="modal-x" onClick={() => setModal(null)} aria-label="Close"><X size={18} /></button></div><div className="form-scroll"><div className="form-section"><div className="form-section-title">THE BASICS <span>01</span></div><div className="form-grid"><Field label="Restaurant name" required><input required minLength={2} maxLength={160} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="e.g. Milda Kitchen" /></Field><Field label="Restaurant type"><select value={draft.restaurant_type} onChange={(e) => setDraft({ ...draft, restaurant_type: e.target.value })}>{["Restaurant", "Cafe", "Bar & bistro", "Fine dining", "Bakery", "Fast casual", "Other"].map((x) => <option key={x}>{x}</option>)}</select></Field><Field label="Location"><input value={draft.location} onChange={(e) => setDraft({ ...draft, location: e.target.value })} placeholder="Riga, Latvia" /></Field><Field label="Website"><input type="url" value={draft.website} onChange={(e) => setDraft({ ...draft, website: e.target.value })} placeholder="https://yourrestaurant.com" /></Field><Field label="Street address"><input value={draft.address} onChange={(e) => setDraft({ ...draft, address: e.target.value })} /></Field><Field label="Phone"><input value={draft.phone} onChange={(e) => setDraft({ ...draft, phone: e.target.value })} /></Field><Field label="Status"><select value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value })}><option value="active">Active</option><option value="paused">Paused</option><option value="closed">Closed</option></select></Field><Field label="Logo image"><input type="file" accept="image/jpeg,image/png,image/webp,image/gif" onChange={(e) => { const f=e.target.files?.[0]||null; if(f && f.size>8388608){setError("Images must be 8 MB or smaller.");e.target.value="";return;} setLogoFile(f); setImagePreviews({...imagePreviews,logo:f?URL.createObjectURL(f):""}); }} />{(imagePreviews.logo || draft.logo_url) && <img className="upload-preview" src={imagePreviews.logo || draft.logo_url} alt="Logo preview" />}</Field><Field label="Cover photo"><input type="file" accept="image/jpeg,image/png,image/webp,image/gif" onChange={(e) => { const f=e.target.files?.[0]||null; if(f && f.size>8388608){setError("Images must be 8 MB or smaller.");e.target.value="";return;} setCoverFile(f); setImagePreviews({...imagePreviews,cover:f?URL.createObjectURL(f):""}); }} />{(imagePreviews.cover || draft.cover_url) && <img className="upload-preview cover-preview" src={imagePreviews.cover || draft.cover_url} alt="Cover preview" />}</Field><Field label="Opening hours"><input value={draft.opening_hours?.week || ""} onChange={(e) => setDraft({ ...draft, opening_hours: { ...draft.opening_hours, week: e.target.value } })} placeholder="Mon–Sun, 9:00 AM–10:00 PM" /></Field><Field label="About the restaurant" wide><textarea rows={3} maxLength={2000} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} placeholder="Your story, signature dishes, what makes you special…" /></Field></div></div><div className="form-section"><div className="form-section-title">BRAND & AUDIENCE <span>02</span></div><div className="form-grid"><Field label="Preferred language"><select value={draft.preferred_language} onChange={(e) => setDraft({ ...draft, preferred_language: e.target.value })}>{["English", "Latvian", "Russian", "Lithuanian", "Estonian", "German", "French", "Spanish"].map((x) => <option key={x}>{x}</option>)}</select></Field><Field label="Brand tone"><input value={draft.brand_tone} onChange={(e) => setDraft({ ...draft, brand_tone: e.target.value })} placeholder="e.g. Warm, modern, neighborhood" /></Field><Field label="Target audience" wide><input value={draft.target_audience} onChange={(e) => setDraft({ ...draft, target_audience: e.target.value })} placeholder="e.g. Local professionals, young families…" /></Field></div></div><div className="form-section"><div className="form-section-title">SOCIAL PRESENCE <span>03</span></div><div className="form-grid"><Field label="Instagram"><input value={draft.social_links.instagram || ""} onChange={(e) => setDraft({ ...draft, social_links: { ...draft.social_links, instagram: e.target.value } })} placeholder="@yourrestaurant" /></Field><Field label="Facebook"><input value={draft.social_links.facebook || ""} onChange={(e) => setDraft({ ...draft, social_links: { ...draft.social_links, facebook: e.target.value } })} placeholder="facebook.com/yourrestaurant" /></Field><Field label="TikTok"><input value={draft.social_links.tiktok || ""} onChange={(e) => setDraft({ ...draft, social_links: { ...draft.social_links, tiktok: e.target.value } })} placeholder="@yourrestaurant" /></Field></div></div><div className="form-section"><div className="form-section-title">MARKETING GOALS <span>04</span></div><div className="goal-options">{goals.map((goal) => <button type="button" key={goal} onClick={() => changeGoal(goal)} className={`goal-chip ${draft.marketing_goals.includes(goal) ? "selected" : ""}`}>{draft.marketing_goals.includes(goal) && <Check size={13} />}{goal}</button>)}</div></div>{error && <div className="inline-error">{error}</div>}</div><div className="modal-footer"><span>Profile details guide future campaign work.</span><div><button type="button" className="button-secondary" onClick={() => setModal(null)}>Cancel</button><button className="button-primary" type="submit" disabled={saving}>{saving ? <><LoaderCircle className="spin" size={15} /> Saving</> : <><Check size={15} /> {modal === "edit" ? "Save changes" : "Add restaurant"}</>}</button></div></div></form>}
    </div>}
    {accountOpen && <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setAccountOpen(false); }}><div className="confirm-dialog account-dialog"><button className="modal-x" onClick={() => setAccountOpen(false)} aria-label="Close"><X size={18} /></button><div className="profile-avatar">{initials(currentUser?.email || "User")}</div><h2>{currentUser?.email}</h2><p>Signed in. Restaurant and campaign records are scoped to this account.</p><div className="dialog-actions"><button className="button-secondary" onClick={() => setAccountOpen(false)}>Close</button><button className="button-primary" onClick={() => void logout()}>Sign out</button></div></div></div>}
    {noticeOpen && <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setNoticeOpen(false); }}><div className="confirm-dialog"><button className="modal-x" onClick={() => setNoticeOpen(false)} aria-label="Close"><X size={18} /></button><div className="eyebrow">NOTIFICATIONS</div><h2>Nothing new right now</h2><p>Campaign and approval notifications will appear here when connected.</p><div className="dialog-actions"><button className="button-primary" onClick={() => setNoticeOpen(false)}>Done</button></div></div></div>}
    {toast && <div className={`toast ${toast.toLowerCase().includes("failed") ? "toast-error" : ""}`} role="status">{toast.toLowerCase().includes("failed") ? <X size={16} /> : <Check size={16} />}{toast}</div>}
  </main>;
}

function Field({ label, required, wide, children }: { label: string; required?: boolean; wide?: boolean; children: React.ReactNode }) { return <label className={`field ${wide ? "field-wide" : ""}`}><span>{label}{required && <i> *</i>}</span>{children}</label>; }

function WorkforceDashboard({ role, userName, restaurants, permissions, onTasks, onEmployees, onAgents, onReports }: { role: string; userName: string; restaurants: Restaurant[]; permissions: string[]; onTasks: () => void; onEmployees: () => void; onAgents: () => void; onReports: () => void }) {
  const [tasks, setTasks] = useState<{ id: number; title: string; status: string; restaurant_id: number; priority: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const canViewTasks = permissions.includes("tasks.view");
  useEffect(() => {
    if (!canViewTasks) { setTasks([]); return; }
    let cancelled = false;
    setLoading(true); setError("");
    void Promise.all(restaurants.map(async (restaurant) => {
      const response = await apiFetch(`${API}/workforce/tasks?restaurant_id=${restaurant.id}`);
      if (response.status === 403 || response.status === 404) return [];
      if (!response.ok) throw new Error("Could not load assigned task totals.");
      return await response.json() as { id: number; title: string; status: string; restaurant_id: number; priority: string }[];
    })).then((rows) => { if (!cancelled) setTasks(rows.flat()); })
      .catch((reason: unknown) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "Could not load assigned task totals."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [canViewTasks, restaurants]);
  const roleLabel = role === "RESTAURANT_ADMIN" ? "Restaurant Admin" : role === "DEPARTMENT_MANAGER" ? "Department Manager" : role === "EMPLOYEE" ? "Employee" : "Restaurant Team";
  const openTasks = tasks.filter((task) => ["pending", "in_progress"].includes(task.status)).length;
  const reviewTasks = tasks.filter((task) => task.status === "in_review").length;
  const actions = [
    canViewTasks && { label: "View assigned tasks", permission: "tasks.view", onClick: onTasks },
    permissions.includes("employees.view") && { label: "Manage team", permission: "employees.view", onClick: onEmployees },
    permissions.includes("agents.view") && { label: "AI workforce", permission: "agents.view", onClick: onAgents },
    permissions.includes("reports.view") && { label: "View reports", permission: "reports.view", onClick: onReports },
  ].filter((action): action is { label: string; permission: string; onClick: () => void } => Boolean(action));
  return <div className="campaign-page">
    <div className="welcome-row"><div><div className="eyebrow">RESTAURANT WORKSPACE <span className="eyebrow-dot" /> {roleLabel.toUpperCase()}</div><h1>{roleLabel} dashboard</h1><p className="page-subtitle">Welcome, {userName}. Your view follows your restaurant membership and assigned permissions.</p></div></div>
    {error && <div className="campaign-error" role="alert">{error}</div>}
    <div className="analytics-small-grid">
      <div className="panel analytics-small"><span>WORKSPACES</span><b>{restaurants.length}</b><i>Restaurants you can access</i><Store size={17} /></div>
      {canViewTasks && <div className="panel analytics-small"><span>OPEN TASKS</span><b>{loading ? "…" : openTasks}</b><i>Pending or in progress</i><ClipboardCheck size={17} /></div>}
      {canViewTasks && <div className="panel analytics-small"><span>IN REVIEW</span><b>{loading ? "…" : reviewTasks}</b><i>Waiting for a review decision</i><ShieldCheck size={17} /></div>}
    </div>
    {actions.length ? <section className="campaign-panel-card"><span className="campaign-overline">YOUR PERMITTED TOOLS</span><h2>Continue your work</h2><div className="dialog-actions">{actions.map((action) => <button className="button-secondary" key={action.permission} onClick={action.onClick}>{action.label}</button>)}</div></section> : <div className="campaign-empty"><h3>No workspace tools are assigned yet</h3><p>Ask a restaurant manager to assign your account tasks or permissions.</p></div>}
  </div>;
}

function Overview({ summary, restaurants, busy, userName, onAdd, onBrowse, onAgents, onCampaigns, onSocial, onView }: { summary: Summary | null; restaurants: Restaurant[]; busy: boolean; userName: string; onAdd: () => void; onBrowse: () => void; onAgents: () => void; onCampaigns: () => void; onSocial: () => void; onView: (r: Restaurant) => void }) {
  const series = summary?.campaign_activity || [];
  const maxCampaigns = Math.max(1, ...series.map((point) => point.campaigns));
  const points = series.map((point, index) => ({
    x: series.length <= 1 ? 360 : (index / (series.length - 1)) * 720,
    y: 164 - (point.campaigns / maxCampaigns) * 132,
  }));
  const linePath = points.map((point, index) => `${index ? "L" : "M"}${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(" ");
  const areaPath = points.length ? `${linePath} L720,188 L0,188 Z` : "";
  const xLabels = [0, 5, 10, 15, 20, 25, 29].filter((index) => index < series.length).map((index) => {
    const [year, month, day] = series[index].date.split("-").map(Number);
    return new Intl.DateTimeFormat("en", { month: "short", day: "numeric" }).format(new Date(year, month - 1, day, 12));
  });
  const cards = [
    { title: "Restaurants", value: summary?.total_restaurants ?? "Unavailable", note: "Across your workspace", icon: Store, color: "purple" },
    { title: "Menu items", value: summary?.total_menu_items ?? "Unavailable", note: "Across your restaurant menus", icon: Menu, color: "green" },
    { title: "Social accounts", value: summary ? Object.values(summary.social_connection_status).filter((state) => state === "connected").length : "Unavailable", note: "Connected Instagram & Facebook accounts", icon: Instagram, color: "pink" },
    { title: "Active campaigns", value: summary?.active_campaigns ?? "Unavailable", note: "Campaigns currently running", icon: Megaphone, color: "blue" },
  ];
  return <><div className="welcome-row"><div><div className="eyebrow">YOUR WORKSPACE <span className="eyebrow-dot" /> AT A GLANCE</div><h1>Welcome back!</h1><p className="page-subtitle">Good to see you, {userName}. Here is what is happening across your restaurant workspace.</p></div><button className="button-primary" onClick={onAdd}><Plus size={16} /> Add restaurant</button></div>
    <div className="stat-grid">{cards.map((c) => { const Icon = c.icon; return <div className="stat-card" key={c.title}><div className="stat-card-top"><span>{c.title}</span><div className={`stat-icon ${c.color}`}><Icon size={17} /></div></div><div className="stat-value-row"><strong>{busy ? <span className="skeleton-value" /> : c.value}</strong></div><div className="stat-note">{c.note}</div></div>; })}</div>
    <div className="dashboard-grid"><div className="panel campaign-panel"><div className="panel-head"><div><div className="panel-kicker">YOUR MOMENTUM <span className="live-pill"><i /> LIVE</span></div><h2>Campaign activity</h2><p>Campaigns created during the last 30 days.</p></div><span className="select-button static-control">Last 30 days</span></div><div className="chart-summary"><div><span>Campaigns this month</span><strong>{summary?.campaigns_this_month ?? "—"}</strong></div><div className="chart-separator" /><div><span>Approval rate</span><strong>{summary?.approval_rate === null || summary?.approval_rate === undefined ? "No decisions" : `${summary.approval_rate}%`}</strong></div><div className="chart-legend"><i /> Campaigns created per day</div></div><div className="chart"><div className="chart-y"><span>{maxCampaigns}</span><span>{Math.ceil(maxCampaigns * .75)}</span><span>{Math.ceil(maxCampaigns * .5)}</span><span>{Math.ceil(maxCampaigns * .25)}</span><span>0</span></div><div className="chart-main"><div className="chart-lines"><i /><i /><i /><i /><i /></div><svg className="chart-svg" viewBox="0 0 720 188" preserveAspectRatio="none" role="img" aria-label="Database backed campaign starts by day for the last 30 days"><defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#8b7cf8" stopOpacity=".22" /><stop offset="100%" stopColor="#8b7cf8" stopOpacity="0" /></linearGradient></defs>{areaPath && <path d={areaPath} fill="url(#fill)" />}<path d={linePath} fill="none" stroke="#8c7cf6" strokeWidth="2.5" vectorEffect="non-scaling-stroke" /></svg><div className="chart-x">{xLabels.map((label, index) => <span key={`${label}-${index}`}>{label}</span>)}</div></div></div><div className="chart-foot"><span><i /> {summary?.total_campaigns ?? 0} campaigns in this account</span><span>Campaign starts only; reach and engagement are not connected.</span></div></div>
      <div className="panel agents-panel"><div className="panel-head compact"><div><div className="panel-kicker">YOUR CREW</div><h2>AI team status</h2><p>Eight specialists, one thoughtful team.</p></div><button className="circle-arrow" aria-label="View agents" onClick={onAgents}><ArrowUpRight size={16} /></button></div><div className="agent-status-list">{agentList.map((a) => <div className="agent-status-row" key={a.name}><div className={`agent-avatar ${a.color}`}>{a.initials}</div><div className="agent-status-copy"><b>{a.name}</b><small>{a.role}</small></div><span className="status-label on-hold"><i />{a.state}</span></div>)}</div><div className="agent-note"><Sparkles size={14} /> Open a campaign to see recorded execution status for each agent.</div></div>
      <div className="panel activity-panel"><div className="panel-head compact"><div><div className="panel-kicker">THE LATEST</div><h2>Recent activity</h2></div><button className="text-link" onClick={onCampaigns}>View campaigns <ArrowRight size={14} /></button></div><div className="activity-list">{(summary?.activity || []).map((a) => <div className="activity-row" key={a.id}><div className={`activity-icon ${a.kind}`}>{a.kind === "approval" ? <ClipboardCheck size={15} /> : a.kind === "content" ? <Instagram size={15} /> : a.kind === "research" ? <Compass size={15} /> : <Target size={15} />}</div><div className="activity-copy"><b>{a.title}</b><span>{a.restaurant} <i>·</i> {a.time}</span></div><ArrowUpRight className="activity-arrow" size={14} /></div>)}</div><div className="activity-foot">{summary?.activity.length ? `Showing ${summary.activity.length} recent campaign${summary.activity.length === 1 ? "" : "s"}.` : "No campaign activity has been recorded yet."}</div></div>
      <div className="panel restaurant-panel"><div className="panel-head compact"><div><div className="panel-kicker">YOUR PORTFOLIO</div><h2>Restaurants</h2></div><button className="text-link" onClick={onBrowse}>View all <ArrowRight size={14} /></button></div>{busy ? <div className="restaurant-empty">Loading restaurants…</div> : restaurants.length === 0 ? <div className="restaurant-empty"><div className="empty-icon"><Store size={21} /></div><b>Your first restaurant starts here</b><span>Add a profile so campaigns can feel like they’re truly yours.</span><button onClick={onAdd}><Plus size={14} /> Add restaurant</button></div> : <div className="portfolio-list">{restaurants.slice(0, 3).map((r, i) => <button className="portfolio-row portfolio-row-button" key={r.id} onClick={() => onView(r)}><div className={`restaurant-avatar avatar-${i % 4}`}>{r.cover_url ? <img src={r.cover_url} alt="" /> : r.logo_url ? <img src={r.logo_url} alt="" /> : initials(r.name)}</div><div className="portfolio-copy"><b>{r.name}</b><span><MapPin size={12} /> {r.location || r.restaurant_type}</span></div><span className="portfolio-type">{r.restaurant_type}</span><ArrowUpRight size={15} /></button>)}</div>}</div>
      <div className="panel integration-overview"><div className="panel-head compact"><div><div className="panel-kicker">CONNECTED CHANNELS</div><h2>Social media integrations</h2><p>Connection status for your restaurant marketing channels.</p></div><button className="button-secondary" onClick={onSocial}>Manage integrations <ArrowUpRight size={15} /></button></div><div className="integration-overview-grid">{["instagram","facebook"].map((platform) => { const state = summary?.social_connection_status?.[platform] || "unknown"; return <div className="integration-overview-item" key={platform}><div className={`integration-mark ${platform}`}><i>{platform === "instagram" ? <Instagram size={18} /> : <Globe2 size={18} />}</i><span>{platform}</span></div><span className={`integration-state ${state === "connected" ? "connected" : "not-connected"}`}><i />{state.replaceAll("_", " ")}</span></div>; })}</div></div>
    </div><div className="bottom-note"><Sparkles size={14} /><span>Your workspace is ready to grow. Start with one restaurant, one idea, and see where it takes you.</span><button onClick={onAdd}>Add a restaurant <ArrowRight size={13} /></button></div></>;
}

function RestaurantsPage({ restaurants, restaurantTypes, query, setQuery, restaurantType, setRestaurantType, sort, setSort, onAdd, onSamples, onView, onEdit, onDelete, busy }: { restaurants: Restaurant[]; restaurantTypes: string[]; query: string; setQuery: (s: string) => void; restaurantType: string; setRestaurantType: (s: string) => void; sort: string; setSort: (s: string) => void; onAdd: () => void; onSamples: () => void; onView: (r: Restaurant) => void; onEdit: (r: Restaurant) => void; onDelete: (r: Restaurant) => void; busy: boolean }) {
  return <><div className="welcome-row restaurants-heading"><div><div className="eyebrow">WORKSPACE <span className="eyebrow-dot" /> YOUR PORTFOLIO</div><h1>Restaurants</h1><p className="page-subtitle">Manage restaurant profiles, menus, and marketing assets. Sample profiles are clearly labeled.</p></div><div className="directory-header-actions"><button className="button-secondary" onClick={onSamples}>Add sample data</button><button className="button-primary" onClick={onAdd}><Plus size={16} /> Add restaurant</button></div></div><div className="directory-toolbar"><div className="directory-count"><b>{restaurants.length}</b> restaurants <span>in this view</span></div><div className="directory-tools"><label className="search-box"><Search size={15} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search restaurants…" /></label><select aria-label="Filter by restaurant type" className="filter-select" value={restaurantType} onChange={(e) => setRestaurantType(e.target.value)}><option>All types</option>{restaurantTypes.map((type) => <option key={type}>{type}</option>)}</select><select aria-label="Sort restaurants" className="filter-select" value={sort} onChange={e=>setSort(e.target.value)}><option value="name">Name A–Z</option><option value="type">Cuisine</option><option value="recent">Recently added</option></select></div></div>{busy ? <div className="directory-empty"><LoaderCircle className="spin" /> Loading restaurant portfolio…</div> : restaurants.length === 0 ? <div className="directory-empty"><div className="empty-icon"><Store size={22} /></div><h3>{query || restaurantType !== "All types" ? "No restaurants match these filters" : "Add your first restaurant"}</h3><p>{query || restaurantType !== "All types" ? "Try another search or category." : "Create a profile or add the labeled sample restaurants to explore menus."}</p>{!query && restaurantType === "All types" && <div className="directory-header-actions"><button className="button-secondary" onClick={onSamples}>Add sample data</button><button className="button-primary" onClick={onAdd}><Plus size={15} /> Add restaurant</button></div>}</div> : <div className="restaurant-cards">{restaurants.map((r) => <article className="restaurant-card" key={r.id}><button className="restaurant-card-open" onClick={() => onView(r)} aria-label={`Open ${r.name} profile`}><div className="restaurant-card-cover">{r.cover_url ? <img src={r.cover_url} alt={`${r.name} cover`} /> : <div className="restaurant-cover-fallback"><Store size={28} /><span>No cover uploaded</span></div>}<span className={`restaurant-status status-${r.status || "active"}`}>{r.status || "active"}</span></div><div className="restaurant-card-body"><div className="restaurant-card-logo">{r.logo_url ? <img src={r.logo_url} alt={`${r.name} logo`} /> : initials(r.name)}</div><div className="restaurant-card-title"><h2>{r.name}</h2><span className="type-pill">{r.restaurant_type}</span></div><p>{r.description || "Add a short introduction to complete this profile."}</p><div className="restaurant-card-location"><MapPin size={14} />{r.location || r.address || "Location not added"}</div></div></button><div className="restaurant-card-actions"><button className="button-secondary" onClick={() => onView(r)}>View profile</button><button className="icon-button" onClick={() => onEdit(r)} aria-label={`Edit ${r.name}`}><Settings size={16} /></button><button className="icon-button" onClick={() => onDelete(r)} aria-label={`Delete ${r.name}`}><Trash2 size={16} /></button></div></article>)}</div>}</>;
}
function RestaurantProfile({ restaurant: r, onClose, onEdit }: { restaurant: Restaurant; onClose: () => void; onEdit: () => void }) {
  return <div className="profile-modal"><div className="profile-modal-head"><button className="back-link" onClick={onClose}><ArrowLeft size={15} /> Restaurants</button><button className="modal-x" onClick={onClose} aria-label="Close"><X size={18} /></button></div><div className="profile-cover">{r.cover_url ? <img src={r.cover_url} alt={`${r.name} cover`} /> : <div className="restaurant-cover-fallback"><Store size={24} /><span>Cover photo not added</span></div>}</div><div className="profile-hero"><div className="restaurant-avatar avatar-0 profile-avatar-large">{r.logo_url ? <img src={r.logo_url} alt={`${r.name} logo`} /> : initials(r.name)}</div><div className="profile-title"><span className="type-pill">{r.restaurant_type}</span><h2>{r.name}</h2><p><MapPin size={14} />{r.location || "Address not added yet"}</p></div><button className="button-secondary" onClick={onEdit}><Settings size={14} /> Edit profile</button></div><div className="profile-description">{r.description || "Add a short story about what makes this restaurant special."}</div><div className="profile-details"><ProfileDetail icon={Globe2} label="WEBSITE / CONTACT" value={r.website || "Not added yet"} /><ProfileDetail icon={Users} label="TARGET AUDIENCE" value={r.target_audience || "Not defined yet"} /><ProfileDetail icon={Sparkles} label="BRAND TONE" value={r.brand_tone || "Not defined yet"} /><ProfileDetail icon={Globe2} label="PREFERRED LANGUAGE" value={r.preferred_language} /><ProfileDetail icon={MapPin} label="ADDRESS" value={r.address || r.location || "Not added"} /><ProfileDetail icon={Globe2} label="PHONE" value={r.phone || "Not added"} /><ProfileDetail icon={CalendarDays} label="OPENING HOURS" value={r.opening_hours?.week || "Not added"} /></div><div className="profile-block"><div className="form-section-title">MARKETING GOALS <span>{r.marketing_goals?.length || 0}</span></div><div className="goal-options">{r.marketing_goals?.length ? r.marketing_goals.map((g) => <span className="goal-chip selected static-chip" key={g}><Check size={13} />{g}</span>) : <span className="profile-muted">No marketing goals added yet.</span>}</div></div><div className="profile-block"><div className="form-section-title">SOCIAL & CONTACT LINKS</div><div className="social-profile-links">{r.website && <a href={r.website} target="_blank" rel="noreferrer"><Globe2 size={15} /><span>Website</span><b>{currency(r.website)}</b></a>}{Object.entries(r.social_links || {}).filter(([, value]) => value).map(([name, value]) => <a key={name} href={socialUrl(name, value)} target="_blank" rel="noreferrer"><Instagram size={15} /><span>{name}</span><b>{value}</b></a>)}{!r.website && !Object.values(r.social_links || {}).some(Boolean) && <span className="profile-muted">No website or social contact links added yet.</span>}</div></div><MenuManager restaurantId={r.id} /></div>;
}
function ProfileDetail({ icon: Icon, label, value }: { icon: typeof Globe2; label: string; value: string }) { return <div className="profile-detail"><Icon size={15} /><span>{label}</span><b>{value}</b></div>; }

type MenuCategory = {id:number;name:string;description:string;sort_order:number};
type MenuItem = {id:number;category_id:number;name:string;description:string;price:number;currency:string;photo_url:string;available:boolean};
function MenuManager({restaurantId}:{restaurantId:number}) {
  const [categories,setCategories]=useState<MenuCategory[]>([]); const [items,setItems]=useState<MenuItem[]>([]); const [categoryName,setCategoryName]=useState(""); const [search,setSearch]=useState("");
  const [name,setName]=useState(""); const [description,setDescription]=useState(""); const [price,setPrice]=useState(""); const [categoryId,setCategoryId]=useState(""); const [busy,setBusy]=useState(false); const [message,setMessage]=useState(""); const [editing,setEditing]=useState<number|null>(null); const [available,setAvailable]=useState(true); const [foodPhoto,setFoodPhoto]=useState<File|null>(null); const [foodPreview,setFoodPreview]=useState("");
  const load=async()=>{const res=await apiFetch(`${API}/restaurants/${restaurantId}/menu`); if(!res.ok) throw new Error("Could not load this restaurant menu."); const data=await res.json();setCategories(data.categories);setItems(data.items); if(!categoryId&&data.categories[0])setCategoryId(String(data.categories[0].id));};
  useEffect(()=>{void load().catch(e=>setMessage(e.message));},[restaurantId]);
  async function addCategory(e:React.FormEvent){e.preventDefault();setBusy(true);setMessage("");try{const res=await apiFetch(`${API}/restaurants/${restaurantId}/menu/categories`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:categoryName})});if(!res.ok)throw new Error("Could not add category.");setCategoryName("");await load();}catch(e){setMessage(e instanceof Error?e.message:"Request failed");}finally{setBusy(false);}}
  async function saveItem(e:React.FormEvent){e.preventDefault();setBusy(true);setMessage("");try{let photoUrl="";if(foodPhoto){const data=new FormData();data.append("file",foodPhoto);const uploaded=await apiFetch(`${API}/restaurants/${restaurantId}/images?kind=food`,{method:"POST",body:data});if(!uploaded.ok)throw new Error("Could not upload food photo.");const asset=await uploaded.json();photoUrl=`${API.replace(/\/api\/v1\/?$/,"")}${asset.url}`;}const old=items.find(i=>i.id===editing);const body={category_id:Number(categoryId),name,description,price:Number(price),currency:old?.currency||"USD",available,photo_url:photoUrl||old?.photo_url||""};const url=editing?`${API}/restaurants/${restaurantId}/menu/items/${editing}`:`${API}/restaurants/${restaurantId}/menu/items`;const res=await apiFetch(url,{method:editing?"PUT":"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});if(!res.ok)throw new Error("Could not save menu item.");setName("");setDescription("");setPrice("");setEditing(null);setAvailable(true);setFoodPhoto(null);setFoodPreview("");await load();}catch(e){setMessage(e instanceof Error?e.message:"Request failed");}finally{setBusy(false);}}
  async function remove(path:string){if(!window.confirm("Delete this menu entry?"))return;const res=await apiFetch(`${API}/restaurants/${restaurantId}/menu/${path}`,{method:"DELETE"});if(!res.ok){setMessage("Could not delete this menu entry.");return;}await load();}
  return <section className="profile-block menu-manager"><div className="form-section-title">RESTAURANT MENU <span>{items.length} items</span></div><p className="profile-muted">This menu belongs to this restaurant. Customer preview: <a href={`/menu/${restaurantId}`} target="_blank" rel="noreferrer">open public menu</a></p>{message&&<div className="inline-error">{message}</div>}<form className="menu-category-form" onSubmit={addCategory}><input aria-label="New category name" value={categoryName} onChange={e=>setCategoryName(e.target.value)} placeholder="Category name, e.g. Small plates" required/><button className="button-secondary" disabled={busy}>Add category</button></form><form className="menu-item-form" onSubmit={saveItem}><select aria-label="Menu category" value={categoryId} onChange={e=>setCategoryId(e.target.value)} required><option value="">Choose category</option>{categories.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select><input value={name} onChange={e=>setName(e.target.value)} placeholder="Item name" required/><input value={description} onChange={e=>setDescription(e.target.value)} placeholder="Description"/><input type="number" min="0" step="0.01" value={price} onChange={e=>setPrice(e.target.value)} placeholder="Price (USD)" required/><label className="menu-available"><input type="checkbox" checked={available} onChange={e=>setAvailable(e.target.checked)}/> Available</label><input type="file" aria-label="Food photo" accept="image/jpeg,image/png,image/webp,image/gif" onChange={e=>{const f=e.target.files?.[0]||null;if(f&&f.size>8388608){setMessage("Image must be 8 MB or smaller.");e.target.value="";return;}setFoodPhoto(f);setFoodPreview(f?URL.createObjectURL(f):"");}}/><button className="button-primary" disabled={busy||!categories.length}>{editing?"Save item":"Add item"}</button>{editing&&<button type="button" className="button-secondary" onClick={()=>{setEditing(null);setName("");setDescription("");setPrice("");}}>Cancel</button>}</form>{foodPreview&&<img className="upload-preview" src={foodPreview} alt="Food photo preview"/>}<input className="menu-search" aria-label="Search menu items" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search menu items…"/><div className="menu-category-list">{categories.map(c=><div className="menu-category" key={c.id}><div className="menu-category-head"><b>{c.name}</b><button className="text-button" onClick={()=>{const next=window.prompt("Edit category name",c.name);if(next?.trim())void apiFetch(`${API}/restaurants/${restaurantId}/menu/categories/${c.id}`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:next.trim(),description:c.description,sort_order:c.sort_order})}).then(load);}}>Edit</button><button className="text-button danger-text" onClick={()=>void remove(`categories/${c.id}`)}>Delete</button></div>{items.filter(i=>i.category_id===c.id&&i.name.toLowerCase().includes(search.toLowerCase())).map(item=><div className="menu-item-row" key={item.id}>{item.photo_url&&<img className="menu-item-photo" src={item.photo_url} alt=""/>}<div><b>{item.name}</b><small>{item.description||"No description"}</small></div><span>{item.currency} {item.price.toFixed(2)}</span><span className={item.available?"available":"unavailable"}>{item.available?"Available":"Unavailable"}</span><button className="text-button" onClick={()=>{setEditing(item.id);setAvailable(item.available);setName(item.name);setDescription(item.description);setPrice(String(item.price));setCategoryId(String(item.category_id));}}>Edit</button><button className="text-button danger-text" onClick={()=>void remove(`items/${item.id}`)}>Delete</button></div>)}</div>)}</div></section>;
}

function useProviderStatus() {
  const [status, setStatus] = useState<{ provider: string; mode: string; model: string; configured: boolean; credential_required: boolean } | null>(null);
  const [statusError, setStatusError] = useState("");
  useEffect(() => {
    let active = true;
    void apiFetch(`${API}/dashboard/ai-provider`).then(async (response) => {
      if (!response.ok) throw new Error("Provider status is unavailable.");
      const result = await response.json();
      if (active) setStatus(result);
    }).catch((reason: unknown) => { if (active) setStatusError(reason instanceof Error ? reason.message : "Provider status is unavailable."); });
    return () => { active = false; };
  }, []);
  return { status, statusError };
}

function WorkspaceRecords({section,restaurants}:{section:"Menus"|"QR Menu";restaurants:Restaurant[]}) {
  return <div className="welcome-row"><div><div className="eyebrow">RESTAURANT TOOLS</div><h1>{section}</h1><p className="page-subtitle">{section==="Menus"?"Public menus always show the current available items. Manage categories and items from each restaurant profile.":"Print or download the restaurant’s QR code. It opens the live public menu."}</p>{restaurants.length===0?<div className="empty-state">Add a restaurant to manage menus and QR codes.</div>:<div className="restaurant-cards">{restaurants.map(r=><article className="restaurant-card" key={r.id}><div className="restaurant-card-body"><h2>{r.name}</h2><p>{r.location||r.restaurant_type}</p></div>{section==="Menus"?<div className="restaurant-card-actions"><a className="button-secondary" target="_blank" href={`/menu/${r.id}`}>Open public menu <ArrowUpRight size={14}/></a><span>To edit: Restaurants → open profile → Manage menu</span></div>:<div className="qr-card-content"><img src={`${API}/public/restaurants/${r.id}/qr.png`} alt={`QR code for ${r.name} menu`}/><a className="button-secondary" download={`${r.name.replace(/[^a-z0-9]+/gi,"-").toLowerCase()}-menu-qr.png`} href={`${API}/public/restaurants/${r.id}/qr.png`}>Download PNG</a><a className="button-secondary" target="_blank" href={`/menu/${r.id}`}>Preview menu</a><button className="button-secondary" type="button" onClick={()=>window.print()}>Print</button></div>}</article>)}</div>}</div></div>;
}

type ReviewRow={id:number;restaurant_id:number;customer_name:string;rating:number;comment:string;source:string;response:string;created_at:string};
function ReviewsPage({restaurants}:{restaurants:Restaurant[]}) {
  const [rows,setRows]=useState<ReviewRow[]>([]);const [rid,setRid]=useState("");const [name,setName]=useState("");const [rating,setRating]=useState("5");const [comment,setComment]=useState("");const [busy,setBusy]=useState(false);const [message,setMessage]=useState("");
  async function load(){const res=await apiFetch(`${API}/reviews`);if(res.ok)setRows(await res.json());} useEffect(()=>{void load();if(restaurants[0])setRid(String(restaurants[0].id));},[]);
  async function create(e:React.FormEvent){e.preventDefault();setBusy(true);setMessage("");try{const res=await apiFetch(`${API}/reviews`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({restaurant_id:Number(rid),customer_name:name,rating:Number(rating),comment,source:"manual"})});if(!res.ok)throw new Error("Could not save review");setName("");setComment("");await load();}catch(err){setMessage(err instanceof Error?err.message:"Request failed");}finally{setBusy(false);}}
  async function suggest(row:ReviewRow){const res=await apiFetch(`${API}/reviews/${row.id}/suggest-response`,{method:"POST"});if(res.ok){const {suggestion}=await res.json();const saved=await apiFetch(`${API}/reviews/${row.id}/response`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({response:suggestion})});if(saved.ok)await load();}else setMessage("AI suggestion unavailable. Check provider configuration.");}
  return <><div className="welcome-row"><div><div className="eyebrow">CUSTOMER FEEDBACK</div><h1>Reviews</h1><p className="page-subtitle">Store manually entered reviews and draft owner responses. External review sources are not connected.</p></div></div><form className="panel campaign-form-grid" onSubmit={create}><Field label="Restaurant"><select required value={rid} onChange={e=>setRid(e.target.value)}>{restaurants.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></Field><Field label="Customer name"><input required value={name} onChange={e=>setName(e.target.value)}/></Field><Field label="Rating"><select value={rating} onChange={e=>setRating(e.target.value)}>{[5,4,3,2,1].map(n=><option key={n} value={n}>{n} stars</option>)}</select></Field><Field label="Review comment"><input value={comment} onChange={e=>setComment(e.target.value)}/></Field><button className="button-primary" disabled={busy||!rid}>{busy?"Saving…":"Add review"}</button></form>{message&&<p>{message}</p>}<div className="panel"><h2>Review history</h2>{rows.length===0?<p>No reviews stored yet.</p>:rows.map(r=><article className="operation-row" key={r.id}><div><b>{r.customer_name} · {"★".repeat(r.rating)}</b><p>{r.comment||"No comment"}</p><small>{restaurants.find(x=>x.id===r.restaurant_id)?.name} · {r.source}</small>{r.response&&<blockquote>Response: {r.response}</blockquote>}</div><button className="button-secondary" onClick={()=>void suggest(r)}>AI draft response</button></article>)}</div></>;
}

type ReservationRow={id:number;restaurant_id:number;customer_name:string;contact:string;starts_at:string;guests:number;status:string;notes:string};
function ReservationsPage({restaurants}:{restaurants:Restaurant[]}) {
  const [rows,setRows]=useState<ReservationRow[]>([]);const [rid,setRid]=useState("");const [name,setName]=useState("");const [contact,setContact]=useState("");const [date,setDate]=useState("");const [guests,setGuests]=useState("2");const [busy,setBusy]=useState(false);const [message,setMessage]=useState("");
  async function load(){const res=await apiFetch(`${API}/reservations`);if(res.ok)setRows(await res.json());}useEffect(()=>{void load();if(restaurants[0])setRid(String(restaurants[0].id));},[]);
  async function create(e:React.FormEvent){e.preventDefault();setBusy(true);try{const res=await apiFetch(`${API}/reservations`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({restaurant_id:Number(rid),customer_name:name,contact,starts_at:new Date(date).toISOString(),guests:Number(guests)})});if(!res.ok)throw new Error("Could not save reservation");setName("");setContact("");setDate("");await load();}catch(err){setMessage(err instanceof Error?err.message:"Request failed");}finally{setBusy(false);}}
  async function cancel(id:number){const res=await apiFetch(`${API}/reservations/${id}/status`,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({status:"cancelled"})});if(res.ok)await load();}
  return <><div className="welcome-row"><div><div className="eyebrow">RESTAURANT OPERATIONS</div><h1>Reservations</h1><p className="page-subtitle">Manage reservations recorded in this workspace. No external booking service is connected.</p></div></div><form className="panel campaign-form-grid" onSubmit={create}><Field label="Restaurant"><select required value={rid} onChange={e=>setRid(e.target.value)}>{restaurants.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></Field><Field label="Customer"><input required value={name} onChange={e=>setName(e.target.value)}/></Field><Field label="Phone or email"><input required value={contact} onChange={e=>setContact(e.target.value)}/></Field><Field label="Date and time"><input required type="datetime-local" value={date} onChange={e=>setDate(e.target.value)}/></Field><Field label="Guests"><input required type="number" min="1" max="100" value={guests} onChange={e=>setGuests(e.target.value)}/></Field><button className="button-primary" disabled={busy||!rid}>{busy?"Saving…":"Add reservation"}</button></form>{message&&<p>{message}</p>}<div className="panel"><h2>Reservation list</h2>{rows.length===0?<p>No reservations recorded yet.</p>:rows.map(r=><article className="operation-row" key={r.id}><div><b>{r.customer_name} · {r.guests} guests</b><p>{new Date(r.starts_at).toLocaleString()} · {restaurants.find(x=>x.id===r.restaurant_id)?.name}</p><small>{r.contact} · {r.status}</small></div>{r.status!=="cancelled"&&<button className="button-secondary" onClick={()=>void cancel(r.id)}>Cancel</button>}</article>)}</div></>;
}

function MenuAIPage({ restaurants }: { restaurants: Restaurant[] }) {
  const [restaurantId, setRestaurantId] = useState(restaurants[0] ? String(restaurants[0].id) : "");
  const [name, setName] = useState("");
  const [category, setCategory] = useState("");
  const [ingredients, setIngredients] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [provider, setProvider] = useState("");
  async function generate(event: React.FormEvent) {
    event.preventDefault(); setBusy(true); setError(""); setDescription("");
    try {
      const response = await apiFetch(`${API}/restaurants/${restaurantId}/menu/generate-description`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, category, ingredients }) });
      if (!response.ok) throw await readApiError(response, "Could not generate a menu description.");
      const result = await readApiJson<{ description: string; provider: string; mode: string }>(response, "Could not generate a menu description.");
      setDescription(result.description); setProvider(`${result.provider} · ${result.mode}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Menu AI failed."); }
    finally { setBusy(false); }
  }
  return <><div className="welcome-row"><div><div className="eyebrow">RESTAURANT TOOLS</div><h1>Menu AI</h1><p className="page-subtitle">Draft a menu description using the restaurant’s brand tone. Only supplied ingredients are used.</p></div></div><form className="panel campaign-form-grid" onSubmit={generate}><Field label="Restaurant"><select required value={restaurantId} onChange={e => setRestaurantId(e.target.value)}><option value="">Choose a restaurant</option>{restaurants.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></Field><Field label="Menu item"><input value={name} onChange={e => setName(e.target.value)} maxLength={160} required placeholder="e.g. Market vegetable pasta" /></Field><Field label="Category"><input value={category} onChange={e => setCategory(e.target.value)} maxLength={100} placeholder="e.g. Mains" /></Field><Field label="Known ingredients"><input value={ingredients} onChange={e => setIngredients(e.target.value)} maxLength={1000} placeholder="Only ingredients you can confirm" /></Field><button className="button-primary" disabled={busy || !restaurantId}>{busy ? "Generating…" : "Generate description"}</button></form>{error && <div className="campaign-error" role="alert">{error}</div>}{description && <section className="panel"><div className="panel-head"><div><div className="panel-kicker">DRAFT DESCRIPTION</div><h2>{name}</h2></div><span>{provider}</span></div><p>{description}</p><button className="button-secondary" onClick={() => void navigator.clipboard.writeText(description)}>Copy description</button><p className="profile-muted">Review the draft, then add it to the menu from Restaurants → Manage menu.</p></section>}</>;
}

function RestaurantAssistantPage({ restaurants }: { restaurants: Restaurant[] }) {
  const [restaurantId, setRestaurantId] = useState(restaurants[0] ? String(restaurants[0].id) : "");
  const [messages, setMessages] = useState<{ role: "user" | "assistant"; content: string }[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [provider, setProvider] = useState("");
  async function send(event: React.FormEvent) {
    event.preventDefault(); const question = message.trim(); if (!question || !restaurantId || busy) return;
    const history = messages.slice(-12); setMessages(current => [...current, { role: "user", content: question }]); setMessage(""); setBusy(true); setError("");
    try {
      const response = await apiFetch(`${API}/ai/assistant`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ restaurant_id: Number(restaurantId), message: question, history }) });
      if (!response.ok) throw await readApiError(response, "Assistant request failed.");
      const result = await readApiJson<{ answer: string; provider: string; mode: string }>(response, "Assistant request failed.");
      setMessages(current => [...current, { role: "assistant", content: result.answer }]); setProvider(`${result.provider} · ${result.mode}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Assistant request failed."); }
    finally { setBusy(false); }
  }
  return <><div className="welcome-row"><div><div className="eyebrow">RESTAURANT TOOLS</div><h1>Restaurant Assistant</h1><p className="page-subtitle">Ask about the selected restaurant and its available menu. Answers use profile data and menu details.</p></div>{provider && <span className="illustrative-badge">{provider}</span>}</div><section className="panel"><Field label="Restaurant"><select value={restaurantId} onChange={e => { setRestaurantId(e.target.value); setMessages([]); setError(""); }}><option value="">Choose a restaurant</option>{restaurants.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></Field><div className="agent-run-results" aria-live="polite">{messages.length === 0 ? <p className="profile-muted">Ask about menu items, location, brand details, or help drafting a response.</p> : messages.map((entry, index) => <article className="operation-row" key={`${index}-${entry.role}`}><b>{entry.role === "user" ? "You" : "Assistant"}</b><p>{entry.content}</p></article>)}{busy && <p>Thinking…</p>}</div>{error && <div className="campaign-error" role="alert">{error}</div>}<form className="social-form-grid" onSubmit={send}><label className="field field-wide"><span>Your question</span><textarea rows={3} maxLength={4000} value={message} onChange={e => setMessage(e.target.value)} placeholder="What vegetarian mains are on our menu?" required /></label><button className="button-primary" disabled={busy || !restaurantId || !message.trim()}>{busy ? "Sending…" : "Ask assistant"}</button></form></section></>;
}

type AgentExecutionResult = {
  id: number; restaurant_id: number; agent: string; status: string; provider: string; mode: string;
  inputs: Record<string, unknown>; output: Record<string, unknown>; error: string;
  workflow_id: string; created_at: string;
};

const agentOutputFields: Record<string, { key: string; label: string; variant?: "lead" | "list" | "status" }[]> = {
  "Marketing Strategist": [
    { key: "strategy", label: "Strategy", variant: "lead" }, { key: "audiences", label: "Audiences", variant: "list" },
    { key: "channels", label: "Channels", variant: "list" }, { key: "objectives", label: "Objectives", variant: "list" },
    { key: "plan", label: "Plan", variant: "list" },
  ],
  "Content Creator": [
    { key: "caption", label: "Caption", variant: "lead" }, { key: "hashtags", label: "Hashtags", variant: "list" },
    { key: "short_description", label: "Short description" }, { key: "language", label: "Language", variant: "status" },
  ],
  "Social Media Manager": [
    { key: "calendar", label: "Draft content calendar", variant: "list" }, { key: "cadence", label: "Cadence" },
    { key: "draft_status", label: "Draft status", variant: "status" },
  ],
  "SEO Specialist": [
    { key: "title", label: "Search title", variant: "lead" }, { key: "description", label: "Search description" },
    { key: "keywords", label: "Keywords", variant: "list" }, { key: "recommendations", label: "Recommendations", variant: "list" },
  ],
  "Campaign Manager": [
    { key: "campaign_name", label: "Campaign name", variant: "lead" }, { key: "objective", label: "Objective" },
    { key: "audience", label: "Audience" }, { key: "budget_allocation", label: "Budget allocation", variant: "list" },
    { key: "milestones", label: "Milestones", variant: "list" }, { key: "status", label: "Campaign status", variant: "status" },
  ],
  "Data Analyst": [
    { key: "observations", label: "Observations", variant: "list" }, { key: "trends", label: "Trends", variant: "list" },
    { key: "limitations", label: "Limitations", variant: "list" }, { key: "recommendations", label: "Recommendations", variant: "list" },
  ],
  "Quality Assurance": [
    { key: "approved", label: "Review decision", variant: "status" }, { key: "score", label: "Review score" },
    { key: "issues", label: "Issues", variant: "list" }, { key: "recommendations", label: "Recommendations", variant: "list" },
  ],
};

function AgentOutputField({ field, value }: { field: { key: string; label: string; variant?: "lead" | "list" | "status" }; value: unknown }) {
  if (value === undefined || value === null) return null;
  const className = ["agent-output-field", field.variant === "lead" ? "agent-output-lead" : "", field.variant === "status" ? "agent-output-status-field" : ""].filter(Boolean).join(" ");
  return <section className={className} key={field.key}>
    <h4>{field.label}</h4>
    <div className={field.variant === "list" ? "agent-output-list" : "agent-output-value"}><StructuredValue value={value} /></div>
  </section>;
}

function AgentOutputView({ execution }: { execution: AgentExecutionResult }) {
  const output = execution.output && typeof execution.output === "object" && !Array.isArray(execution.output) ? execution.output : {};
  if (execution.agent === "Designer") {
    const imageGenerated = output.image_generated === true;
    const imageUrl = typeof output.image_url === "string" && output.image_url.trim() ? output.image_url : "";
    const concepts = output.concepts;
    const providerStatus = typeof output.provider_status === "string" ? output.provider_status : "";
    return <div className="agent-output-layout">
      {imageUrl && imageGenerated ? <img className="social-image-preview agent-output-image" src={imageUrl} alt="Generated campaign visual" /> : execution.status === "running" ? <div className="agent-image-state" role="status">Designer is still working. Image status is not available yet.</div> : imageGenerated ? <div className="agent-image-state">The execution reports an image, but no image URL was returned.</div> : output.image_generated === false ? <div className="agent-image-state">No image was generated for this run.</div> : <div className="agent-image-state">Image generation status was not returned for this execution.</div>}
      {providerStatus && <p className="agent-output-note">{providerStatus}</p>}
      {concepts !== undefined && <AgentOutputField field={{ key: "concepts", label: "Visual concepts", variant: "list" }} value={concepts} />}
      {output.image_prompts !== undefined && <AgentOutputField field={{ key: "image_prompts", label: "Image prompts", variant: "list" }} value={output.image_prompts} />}
    </div>;
  }
  const fields = agentOutputFields[execution.agent] || [];
  const presentFields = fields.filter((field) => output[field.key] !== undefined && output[field.key] !== null);
  if (presentFields.length === 0) {
    return <p className="agent-output-empty">{execution.status === "running" ? "This agent is working. Its output will appear when available." : "No presentation fields were returned for this execution."}</p>;
  }
  return <div className={`agent-output-layout agent-output-grid ${execution.agent === "Content Creator" ? "agent-output-content" : ""}`}>
    {presentFields.map((field) => <AgentOutputField key={field.key} field={field} value={output[field.key]} />)}
  </div>;
}

function AgentWorkflowRunner() {
  const { status, statusError } = useProviderStatus();
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [restaurantId, setRestaurantId] = useState("");
  const [objective, setObjective] = useState("Grow local awareness");
  const [audience, setAudience] = useState("");
  const [budget, setBudget] = useState("500");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    void apiFetch(`${API}/restaurants`).then((response) => response.json()).then((rows: Restaurant[]) => {
      setRestaurants(rows);
      if (rows[0]) {
        setRestaurantId(String(rows[0].id));
        setAudience(rows[0].target_audience || "Local diners");
      }
    });
  }, []);

  async function runWorkflow(event: React.FormEvent) {
    event.preventDefault();
    setRunning(true);
    setError("");
    setResult(null);
    try {
      const response = await apiFetch(`${API}/agents/workflow/async`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          restaurant_id: Number(restaurantId),
          inputs: {
            objective, target_audience: audience, budget: Number(budget), brief: objective, platform: "instagram",
            language: restaurants.find((restaurant) => restaurant.id === Number(restaurantId))?.preferred_language || "English",
            start_date: new Date().toISOString().slice(0, 10),
            end_date: new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10),
          },
        }),
      });
      if (!response.ok) throw await readApiError(response, "Could not start the agent workflow.");
      const started = await readApiJson<{ workflow_id: string }>(response, "Could not start the agent workflow.");
      for (;;) {
        await new Promise((resolve) => window.setTimeout(resolve, 5000));
        const poll = await apiFetch(`${API}/agents/workflow/${encodeURIComponent(started.workflow_id)}`);
        if (!poll.ok) throw await readApiError(poll, "Could not retrieve the agent workflow status.");
        const data = await readApiJson<Record<string, unknown>>(poll, "Could not retrieve the agent workflow status.");
        setResult(data);
        if (data.status !== "running") break;
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Workflow failed");
    } finally {
      setRunning(false);
    }
  }

  const executions = Array.isArray(result?.executions) ? result.executions as AgentExecutionResult[] : [];
  return <>
    <div className="welcome-row"><div><div className="eyebrow">WORKSPACE <span className="eyebrow-dot" /> YOUR AI TEAM</div><h1>Eight specialist agents</h1><p className="page-subtitle">Run any connected agent workflow for your restaurant. Each result is validated and saved to your account.</p></div><span className="illustrative-badge"><Sparkles size={13} /> {status ? `${status.provider} · ${status.mode}` : "Checking provider"}</span></div>
    {statusError && <div className="campaign-error">{statusError}</div>}
    <form className="panel campaign-form-grid" onSubmit={runWorkflow}>
      <Field label="Restaurant" required><select value={restaurantId} onChange={(event) => setRestaurantId(event.target.value)} required><option value="">Choose a restaurant</option>{restaurants.map((restaurant) => <option key={restaurant.id} value={restaurant.id}>{restaurant.name}</option>)}</select></Field>
      <Field label="Campaign objective"><input value={objective} onChange={(event) => setObjective(event.target.value)} required /></Field>
      <Field label="Target audience"><input value={audience} onChange={(event) => setAudience(event.target.value)} required /></Field>
      <Field label="Budget"><input type="number" min="0" value={budget} onChange={(event) => setBudget(event.target.value)} /></Field>
      <button className="button-primary" disabled={running || !restaurantId}><Sparkles size={15} />{running ? "Running agents…" : "Run coordinated workflow"}</button>
    </form>
    {error && <div className="campaign-error" role="alert">{error}</div>}
    <div className="agents-grid">{agentList.map((agent, index) => <div className="panel agent-card" key={agent.name}><div className="agent-card-top"><div className={`agent-avatar large ${agent.color}`}>{agent.initials}</div><span className="agent-number">0{index + 1}</span></div><h3>{agent.name}</h3><p>{agent.role}</p><div className="agent-card-foot"><span><i /> {agent.state}</span><span>AI execution</span></div></div>)}</div>
    {result && <section className="panel agent-workflow-results">
      <div className="agent-workflow-heading"><div><span className="panel-kicker">COORDINATED WORKFLOW</span><h2>Workflow results</h2></div><span className={`agent-execution-status status-${String(result.status).replaceAll("_", "-")}`}>{String(result.status).replaceAll("_", " ")}</span></div>
      <div className="agent-run-results">{executions.map((execution) => <article className="agent-execution-card" key={execution.id}>
        <div className="agent-execution-heading"><div><h3>{execution.agent}</h3><div className="agent-execution-meta"><span>{execution.provider} · {execution.mode}</span>{execution.created_at && <time dateTime={execution.created_at}>{new Date(execution.created_at).toLocaleString()}</time>}</div></div><span className={`agent-execution-status status-${execution.status.replaceAll("_", "-")}`}>{execution.status.replaceAll("_", " ")}</span></div>
        {execution.error && <div className="campaign-error agent-execution-error" role="alert">{execution.error}</div>}
        <AgentOutputView execution={execution} />
        <details className="agent-technical-details"><summary>Technical details</summary><pre>{JSON.stringify({ id: execution.id, workflow_id: execution.workflow_id, restaurant_id: execution.restaurant_id, status: execution.status, provider: execution.provider, mode: execution.mode, inputs: execution.inputs, output: execution.output, error: execution.error, created_at: execution.created_at }, null, 2)}</pre></details>
      </article>)}</div>
      <a className="button-secondary" href={`${API}/agents/executions?restaurant_id=${restaurantId}`} target="_blank" rel="noreferrer">View saved execution history</a>
    </section>}
    <div className="bottom-note"><Sparkles size={14} /><span>Simulation mode does not generate images or claim live results. Gemini image generation runs only when AI_PROVIDER=gemini and GEMINI_API_KEY is configured.</span></div>
  </>;
}

function fieldLabel(value: string) {
  return value
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function StructuredValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="structured-empty">Not provided</span>;
  if (typeof value === "string") return <span>{value || "Not provided"}</span>;
  if (typeof value === "number") return <span>{Number.isFinite(value) ? value : "Not available"}</span>;
  if (typeof value === "boolean") return <span>{value ? "Yes" : "No"}</span>;

  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="structured-empty">None</span>;
    return <ul className="structured-list">{value.map((item, index) => <li key={index}><StructuredValue value={item} /></li>)}</ul>;
  }

  if (typeof value === "object") {
    const fields = value as Record<string, unknown>;
    const feedbackKeys = ["specialist", "issue", "action"];
    if (feedbackKeys.some((key) => Object.prototype.hasOwnProperty.call(fields, key))) {
      return <div className="qa-feedback-entry">
        {feedbackKeys.map((key) => Object.prototype.hasOwnProperty.call(fields, key) && (
          <div className="qa-feedback-field" key={key}>
            <strong>{fieldLabel(key)}</strong>
            <StructuredValue value={fields[key]} />
          </div>
        ))}
      </div>;
    }

    const entries = Object.entries(fields);
    if (entries.length === 0) return <span className="structured-empty">No details</span>;
    return <dl className="structured-fields">
      {entries.map(([key, item]) => <div key={key}>
        <dt>{fieldLabel(key)}</dt>
        <dd><StructuredValue value={item} /></dd>
      </div>)}
    </dl>;
  }

  return <span className="structured-empty">Not available</span>;
}

type CampaignData = {
  id: number; run_id: string | null; restaurant_id: number; restaurant_name: string;
  name: string; objective: string; target_audience: string; budget: number;
  start_date: string; end_date: string; status: string; approval_status: string; provider: string; mode: string;
  run_started_at: string | null; workflow_progress: unknown; agent_outputs: unknown; qa_feedback: unknown;
};

type CampaignWorkflowEntry = { agent?: string; status?: string; detail?: unknown; error?: unknown; diagnostic?: unknown };
type AgentStatus = 'waiting' | 'running' | 'completed' | 'failed';

function workflowEntries(value: unknown): CampaignWorkflowEntry[] {
  if (!Array.isArray(value)) return [];
  return value.filter((entry): entry is CampaignWorkflowEntry => Boolean(entry && typeof entry === 'object' && !Array.isArray(entry)));
}

function campaignAgentStatus(campaign: CampaignData, entries: CampaignWorkflowEntry[], agentName: string): AgentStatus {
  const relevant = entries.filter((entry) => entry.agent === agentName);
  if (relevant.some((entry) => entry.status === 'failed')) return 'failed';
  if (relevant.some((entry) => ['running', 'retrying', 'retry_requested'].includes(entry.status || ''))) return 'running';
  if (agentName === 'Project Manager' && relevant.length === 1 && campaign.status !== 'completed' && campaign.status !== 'needs_revision') {
    return campaign.status === 'running' ? 'running' : 'waiting';
  }
  if (relevant.some((entry) => entry.status === 'completed') || ['completed', 'needs_revision'].includes(campaign.status)) return 'completed';
  return 'waiting';
}

function campaignStatusLabel(status: string) {
  if (status === 'needs_revision') return 'Needs review';
  if (status === 'running') return 'In progress';
  if (status === 'completed') return 'Completed';
  if (status === 'failed') return 'Failed';
  return status.replaceAll('_', ' ');
}

function AgentProgress({ campaign, entries, outputs }: { campaign: CampaignData; entries: CampaignWorkflowEntry[]; outputs: Record<string, unknown> }) {
  const idPrefix = useId().replace(/:/g, "");
  const [expandedDeliverables, setExpandedDeliverables] = useState<Set<string>>(() => new Set());
  const progress = agentList.map((agent) => ({ ...agent, status: campaignAgentStatus(campaign, entries, agent.name) }));
  const completed = progress.filter((agent) => agent.status === 'completed').length;
  const running = progress.some((agent) => agent.status === 'running');
  const percentage = campaign.status === 'completed' || campaign.status === 'needs_revision'
    ? 100
    : Math.round(((completed + (running ? 0.5 : 0)) / progress.length) * 100);
  const toggleDeliverable = (agentName: string) => {
    setExpandedDeliverables((current) => {
      const next = new Set(current);
      if (next.has(agentName)) next.delete(agentName);
      else next.add(agentName);
      return next;
    });
  };
  const openDeliverables = progress.filter((agent) => expandedDeliverables.has(agent.name) && outputs[agent.name] !== undefined);
  return <section className="campaign-agent-section" aria-label="AI team progress">
    <div className="campaign-section-heading"><div><span className="campaign-overline">AI TEAM</span><h3>Campaign team</h3><p>Eight roles working through this campaign.</p></div><span className="campaign-agent-count">{completed} of 8 complete</span></div>
    <div className="campaign-progress-track" role="progressbar" aria-label="Campaign agent progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percentage}><span style={{ width: `${percentage}%` }} /></div>
    <div className="campaign-agent-grid">{progress.map((agent, index) => {
      const output = outputs[agent.name];
      const deliverableId = `${idPrefix}-campaign-deliverable-${index}`;
      const isExpanded = expandedDeliverables.has(agent.name);
      const entry = [...entries].reverse().find((step) => step.agent === agent.name && (step.status === 'failed' || step.status === 'running' || step.status === 'retrying'));
      return <article className={`campaign-agent-card state-${agent.status}`} key={agent.name}>
        <div className="campaign-agent-top"><div className={`agent-avatar ${agent.color}`}>{agent.initials}</div><span className="campaign-agent-index">{String(index + 1).padStart(2, '0')}</span></div>
        <h4>{agent.name}</h4><p className="campaign-agent-role">{agent.role}</p>
        <span className={`campaign-agent-state state-${agent.status}`}><i aria-hidden="true" />{agent.status === 'waiting' ? 'Waiting' : agent.status === 'running' ? 'Working' : agent.status === 'completed' ? 'Complete' : 'Failed'}</span>
        {entry?.error !== undefined && <p className="campaign-agent-error">{String(entry.error)}</p>}
        {output !== undefined && <button type="button" className="campaign-deliverable-toggle" aria-expanded={isExpanded} aria-controls={isExpanded ? deliverableId : undefined} onClick={() => toggleDeliverable(agent.name)}><span>{isExpanded ? 'Hide deliverable' : 'View deliverable'}</span><ChevronRight size={15} aria-hidden="true" /></button>}
      </article>;
    })}</div>
    {openDeliverables.length > 0 && <div className="campaign-deliverable-panels">{openDeliverables.map((agent) => {
      const index = progress.findIndex((item) => item.name === agent.name);
      const deliverableId = `${idPrefix}-campaign-deliverable-${index}`;
      return <section className="campaign-deliverable-panel" id={deliverableId} aria-labelledby={`${deliverableId}-title`} key={agent.name}>
        <header className="campaign-deliverable-panel-header"><div><span className="campaign-overline">CAMPAIGN DELIVERABLE</span><h4 id={`${deliverableId}-title`}>{agent.name}</h4><p>{agent.role}</p></div><button type="button" className="campaign-deliverable-close" onClick={() => toggleDeliverable(agent.name)} aria-label={`Hide ${agent.name} deliverable`}><X size={15} aria-hidden="true" /><span>Hide</span></button></header>
        <div className="campaign-deliverable-panel-content"><StructuredValue value={outputs[agent.name]} /></div>
      </section>;
    })}</div>}
  </section>;
}

function CampaignsPage({ onMutation }: { onMutation: () => void }) {
  const { status: providerStatus, statusError: providerStatusError } = useProviderStatus();
  const [campaigns, setCampaigns] = useState<CampaignData[]>([]);
  const [places, setPlaces] = useState<Restaurant[]>([]);
  const [selected, setSelected] = useState<CampaignData | null>(null);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<CampaignData | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CampaignData | null>(null);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);
  const [problem, setProblem] = useState('');
  const [liveProgress, setLiveProgress] = useState('');
  const [liveCampaign, setLiveCampaign] = useState<CampaignData | null>(null);
  const [historyFilter, setHistoryFilter] = useState<'all' | 'running' | 'completed' | 'attention'>('all');

  async function load() {
    setLoading(true); setProblem('');
    try {
      const [campaignResponse, restaurantResponse] = await Promise.all([apiFetch(`${API}/campaigns`), apiFetch(`${API}/restaurants`)]);
      if (!campaignResponse.ok || !restaurantResponse.ok) throw new Error('Could not load campaign workspace.');
      setCampaigns(await campaignResponse.json()); setPlaces(await restaurantResponse.json());
    } catch (error) { setProblem(error instanceof Error ? error.message : 'Campaign API unavailable.'); }
    finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  useEffect(() => {
    if (selected?.status !== 'running') return;
    let active = true;
    const poll = async () => {
      try {
        const response = await apiFetch(`${API}/campaigns/${selected.id}`);
        if (!response.ok || !active) return;
        const current: CampaignData = await response.json();
        if (!active) return;
        setSelected(current);
        setCampaigns((items) => items.map((item) => item.id === current.id ? current : item));
      } catch { /* Refresh remains available if a polling request fails. */ }
    };
    const timer = window.setInterval(() => void poll(), 2000);
    void poll();
    return () => { active = false; window.clearInterval(timer); };
  }, [selected?.id, selected?.status]);

  async function readError(response: Response) {
    const body = await response.json().catch(() => ({}));
    const message = typeof body.detail === 'string' ? body.detail : body.detail?.message || body.detail?.[0]?.msg || 'Could not complete campaign generation.';
    if (body.detail?.campaign_id) {
      const failed = await apiFetch(`${API}/campaigns/${body.detail.campaign_id}`);
      if (failed.ok) { setSelected(await failed.json()); await load(); }
    }
    throw new Error(message);
  }

  async function create(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setProblem(''); setLiveProgress('Starting campaign…'); setLiveCampaign(null);
    const data = Object.fromEntries(new FormData(event.currentTarget));
    let stopped = false;
    const runId = crypto.randomUUID();
    const poll = async () => {
      try {
        const response = await apiFetch(`${API}/campaigns/runs/${runId}`);
        if (!response.ok) return;
        const current: CampaignData = await response.json();
        if (stopped) return;
        setLiveCampaign(current);
        const entries = workflowEntries(current.workflow_progress);
        const active = [...entries].reverse().find((step) => step.status === 'retrying' || step.status === 'running');
        setLiveProgress(active ? `${active.agent}: ${String(active.detail || active.status)}` : 'Saving completed work…');
      } catch { /* The create request below reports the authoritative error. */ }
    };
    const timer = window.setInterval(() => void poll(), 1000); void poll();
    try {
      const response = await apiFetch(`${API}/campaigns/async`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Campaign-Run-Id': runId },
        body: JSON.stringify({ ...data, restaurant_id: Number(data.restaurant_id), budget: Number(data.budget) }),
      });
      if (!response.ok) await readError(response);
      const campaign = await readApiJson<CampaignData>(response, "Could not create campaign.");
      await load(); setSelected(campaign); setCreating(false);
    } catch (error) { setProblem(error instanceof Error ? error.message : 'Could not create campaign.'); }
    finally { stopped = true; window.clearInterval(timer); setLiveProgress(''); setLiveCampaign(null); setSaving(false); }
  }

  async function saveEdit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    setSaving(true); setProblem(""); setNotice("");
    const data = Object.fromEntries(new FormData(event.currentTarget));
    try {
      const response = await apiFetch(`${API}/campaigns/${editing.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...data, restaurant_id: Number(data.restaurant_id), budget: Number(data.budget) }) });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Could not update campaign.");
      setSelected(body); setEditing(null); setNotice("Campaign updated successfully.");
      await load(); onMutation();
    } catch (error) { setProblem(error instanceof Error ? error.message : "Could not update campaign."); }
    finally { setSaving(false); }
  }

  async function deleteCampaign() {
    if (!deleteTarget) return;
    setSaving(true); setProblem(""); setNotice("");
    try {
      const response = await apiFetch(`${API}/campaigns/${deleteTarget.id}`, { method: "DELETE" });
      if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(typeof body.detail === "string" ? body.detail : "Could not delete campaign."); }
      if (selected?.id === deleteTarget.id) setSelected(null);
      setDeleteTarget(null); setNotice("Campaign deleted successfully.");
      await load(); onMutation();
    } catch (error) { setProblem(error instanceof Error ? error.message : "Could not delete campaign."); }
    finally { setSaving(false); }
  }

  async function retry(campaign: CampaignData, failedAgentOnly = false) {
    setSaving(true); setProblem(''); setLiveProgress('Resuming campaign…');
    let stopped = false;
    const poll = async () => {
      try {
        const response = await apiFetch(`${API}/campaigns/${campaign.id}`);
        if (!response.ok) return;
        const current: CampaignData = await response.json();
        if (stopped) return;
        setSelected(current);
        const active = [...workflowEntries(current.workflow_progress)].reverse().find((step) => step.status === 'retrying' || step.status === 'running');
        setLiveProgress(active ? `${active.agent}: ${String(active.detail || active.status)}` : 'Saving completed work…');
      } catch { /* The retry request below reports the authoritative error. */ }
    };
    const timer = window.setInterval(() => void poll(), 1000); void poll();
    try {
      const suffix = failedAgentOnly ? '?failed_agent_only=true' : '';
      const response = await apiFetch(`${API}/campaigns/${campaign.id}/retry/async${suffix}`, { method: 'POST' });
      if (!response.ok) await readError(response);
      const updated = await readApiJson<CampaignData>(response, "Could not retry campaign.");
      await load(); setSelected(updated);
    } catch (error) { setProblem(error instanceof Error ? error.message : 'Could not retry campaign.'); }
    finally { stopped = true; window.clearInterval(timer); setLiveProgress(''); setSaving(false); }
  }

  async function decide(campaign: CampaignData, decision: 'approved' | 'rejected') {
    setProblem('');
    try {
      const response = await apiFetch(`${API}/approvals/campaigns/${campaign.id}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision, notes: '' }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not save the review decision.');
      }
      const updated = { ...campaign, approval_status: decision };
      setSelected(updated);
      setCampaigns((items) => items.map((item) => item.id === campaign.id ? updated : item));
    } catch (error) { setProblem(error instanceof Error ? error.message : 'Could not save the review decision.'); }
  }

  async function downloadCampaign(campaign: CampaignData, kind: 'export.csv' | 'email-draft.eml') {
    setProblem('');
    try {
      const response = await apiFetch(`${API}/approvals/campaigns/${campaign.id}/${kind}`);
      if (!response.ok) throw new Error('Could not download the campaign file.');
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = kind === 'export.csv' ? `campaign-${campaign.id}.csv` : `campaign-${campaign.id}-draft.eml`;
      document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
    } catch (error) { setProblem(error instanceof Error ? error.message : 'Could not download the campaign file.'); }
  }

  const selectedSteps = workflowEntries(selected?.workflow_progress);
  const selectedOutputs = selected?.agent_outputs && typeof selected.agent_outputs === 'object' && !Array.isArray(selected.agent_outputs)
    ? selected.agent_outputs as Record<string, unknown> : {};
  const qaFeedback = selected?.qa_feedback && typeof selected.qa_feedback === 'object' && !Array.isArray(selected.qa_feedback)
    ? selected.qa_feedback as Record<string, unknown> : {};
  const diagnosticEntry = selectedSteps.find((step) => step.diagnostic && typeof step.diagnostic === 'object' && !Array.isArray(step.diagnostic));
  const providerDiagnostic = diagnosticEntry?.diagnostic as Record<string, unknown> | undefined;
  const staleRun = selected?.status === 'running' && selected.run_started_at !== null && Date.now() - Date.parse(selected.run_started_at) > 15 * 60 * 1000;
  const failedStep = [...selectedSteps].reverse().find((step) => step.status === 'failed');
  const counts = {
    running: campaigns.filter((campaign) => campaign.status === 'running').length,
    completed: campaigns.filter((campaign) => campaign.status === 'completed').length,
    attention: campaigns.filter((campaign) => campaign.status === 'failed' || campaign.status === 'needs_revision').length,
  };
  const visibleCampaigns = campaigns.filter((campaign) => {
    if (historyFilter === 'all') return true;
    if (historyFilter === 'running') return campaign.status === 'running';
    if (historyFilter === 'completed') return campaign.status === 'completed';
    return campaign.status === 'failed' || campaign.status === 'needs_revision';
  });

  return <div className="campaign-page">
    <header className="campaign-page-header"><div><span className="campaign-overline">WORKSPACE / CAMPAIGN PLANNING</span><h1>Campaigns</h1><p>Plan work for your restaurants, follow the AI team, and review campaign deliverables.</p></div><div className="campaign-header-action"><button className="button-primary campaign-new-button" onClick={() => { setProblem(''); setSelected(null); setCreating(true); }} disabled={!places.length}><Plus size={17} /> New campaign</button>{!places.length && <span>Add a restaurant to get started.</span>}</div></header>

    <div className="campaign-provider-note"><Sparkles size={18} /><div><strong>{providerStatus ? `${providerStatus.provider} · ${providerStatus.mode}` : "Checking provider configuration"}</strong><span>{providerStatus ? `Model: ${providerStatus.model || "not specified"}. Campaign progress and saved results remain in campaign history.` : "Provider selection and credentials are managed on the backend."}</span></div></div>
    {providerStatusError && <div className="campaign-error" role="alert">{providerStatusError}</div>}
    {providerStatus && !providerStatus.configured && <div className="campaign-error" role="alert">{providerStatus.provider === "unknown" ? "AI_PROVIDER is invalid. Set it to mock, openai, or gemini in backend/.env." : `${providerStatus.provider} is selected but its API key is missing. Set ${providerStatus.provider === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY"} in backend/.env, then restart the API.`}</div>}
    {problem && <div className="campaign-error" role="alert"><span>{problem}</span><button onClick={() => void load()}>Reload campaigns</button></div>}{notice && <div className="social-notice success" role="status">{notice}</div>}

    <section className="campaign-history-section" aria-labelledby="campaign-history-title">
      <div className="campaign-history-header"><div><span className="campaign-overline">YOUR WORK</span><h2 id="campaign-history-title">Campaign history</h2><p>Open a campaign to review its progress and generated work.</p></div><div className="campaign-history-count">{campaigns.length} {campaigns.length === 1 ? 'campaign' : 'campaigns'}</div></div>
      <div className="campaign-filter-row" role="group" aria-label="Filter campaign history">
        {([{ id: 'all', label: 'All campaigns', count: campaigns.length }, { id: 'running', label: 'In progress', count: counts.running }, { id: 'completed', label: 'Completed', count: counts.completed }, { id: 'attention', label: 'Needs attention', count: counts.attention }] as const).map((filter) => <button key={filter.id} className={`campaign-filter ${historyFilter === filter.id ? 'active' : ''}`} onClick={() => setHistoryFilter(filter.id)} aria-pressed={historyFilter === filter.id}>{filter.label}<span>{filter.count}</span></button>)}
      </div>
      <div className="campaign-history-list">
        {loading ? <div className="campaign-empty"><LoaderCircle className="spin" size={22} /><span>Loading campaign history…</span></div> : visibleCampaigns.length ? visibleCampaigns.map((campaign) => {
          const expanded = selected?.id === campaign.id;
          return <button className={`campaign-history-card ${expanded ? 'selected' : ''}`} key={campaign.id} onClick={() => setSelected(expanded ? null : campaign)} aria-expanded={expanded} aria-controls="campaign-detail">
            <div className="campaign-history-mark"><Megaphone size={19} /></div>
            <div className="campaign-history-main"><div className="campaign-history-title-row"><h3>{campaign.name}</h3><span className={`campaign-status-pill status-${campaign.status}`}><i />{campaignStatusLabel(campaign.status)}</span></div><p>{campaign.restaurant_name}<span aria-hidden="true"> · </span>{campaign.objective}</p><div className="campaign-history-meta"><span>{campaign.start_date} – {campaign.end_date}</span><span>{campaign.mode}</span><span>${campaign.budget.toLocaleString()} budget</span></div></div>
            <ArrowRight className="campaign-history-arrow" size={19} />
          </button>;
        }) : <div className="campaign-empty"><div className="campaign-empty-icon"><Megaphone size={23} /></div><h3>{campaigns.length ? 'No campaigns in this view' : 'Your campaign history starts here'}</h3><p>{campaigns.length ? 'Choose another filter to see more campaigns.' : 'Create your first campaign to coordinate strategy, content, and review in one place.'}</p>{!campaigns.length && <button className="button-primary" onClick={() => setCreating(true)} disabled={!places.length}><Plus size={16} /> Create a campaign</button>}</div>}
      </div>
    </section>

    {selected && <section className="campaign-detail" id="campaign-detail" aria-labelledby="campaign-detail-title">
      <header className="campaign-detail-header"><div className="campaign-detail-title"><span className="campaign-overline">CAMPAIGN OVERVIEW</span><div className="campaign-detail-title-row"><h2 id="campaign-detail-title">{selected.name}</h2><span className={`campaign-status-pill status-${selected.status}`}><i />{campaignStatusLabel(selected.status)}</span></div><p>{selected.restaurant_name} <span aria-hidden="true">?</span> {selected.objective}</p></div><div className="campaign-detail-actions"><button className="button-secondary" onClick={() => void downloadCampaign(selected, 'export.csv')}>Export CSV</button><button className="button-secondary" onClick={() => void downloadCampaign(selected, 'email-draft.eml')}>Email draft</button>{selected.status !== 'running' && <><button className="button-secondary" onClick={() => { setProblem(''); setEditing(selected); }}>Edit campaign</button><button className="button-secondary" onClick={() => setDeleteTarget(selected)}>Delete campaign</button></>}{selected.approval_status === 'pending_human_review' && ['completed', 'needs_revision'].includes(selected.status) && <><button className="button-secondary" onClick={() => void decide(selected, 'rejected')}>Reject</button>{selected.status === 'completed' && qaFeedback.approved === true && <button className="button-primary" onClick={() => void decide(selected, 'approved')}>Approve</button>}</>}{selected.approval_status !== 'pending_human_review' && <span className="campaign-status-pill">{selected.approval_status.replaceAll('_', ' ')}</span>}<button className="button-secondary" onClick={() => setSelected(null)}>Close details</button>{(selected.status === 'failed' || staleRun) && <button className="button-primary" disabled={saving} onClick={() => void retry(selected)}>{saving ? <LoaderCircle className="spin" size={16} /> : <Sparkles size={16} />}{selected.status === 'failed' ? 'Resume campaign' : 'Resume interrupted run'}</button>}{selected.status === 'failed' && failedStep && failedStep.agent !== 'Provider Configuration' && <button className="button-secondary" disabled={saving} onClick={() => void retry(selected, true)}>Retry failed agent</button>}</div></header>
      {selected.status === 'needs_revision' && <div className="campaign-detail-actions"><button className="button-primary" disabled={saving} onClick={() => void retry(selected)}>{saving ? <LoaderCircle className="spin" size={16} /> : <Sparkles size={16} />}Run QA review again</button></div>}
      <div className="campaign-detail-meta"><div><span>DATES</span><strong>{selected.start_date} – {selected.end_date}</strong></div><div><span>BUDGET</span><strong>${selected.budget.toLocaleString()}</strong></div><div><span>PROVIDER</span><strong>{selected.provider} · {selected.mode}</strong></div><div><span>CAMPAIGN ID</span><strong>#{selected.id}</strong></div></div>
      {selected.status === 'failed' && <div className="campaign-failure-banner"><X size={18} /><div><strong>Campaign paused after an error</strong><span>Review the agent status below, then resume after addressing the reported issue.</span></div></div>}
      {saving && <div className="campaign-running-banner"><LoaderCircle className="spin" size={18} /><div><strong>{liveProgress || 'Campaign is running'}</strong><span>Progress is saved as each role completes.</span></div></div>}
      <div className="campaign-detail-grid"><div className="campaign-detail-main">
        <div className="campaign-panel-card"><AgentProgress campaign={selected} entries={selectedSteps} outputs={selectedOutputs} /></div>
        {providerDiagnostic && <div className="campaign-panel-card campaign-diagnostic"><div className="campaign-section-heading"><div><span className="campaign-overline">PROVIDER DETAILS</span><h3>Generation diagnostic</h3></div></div><dl className="structured-fields">{[['HTTP status', providerDiagnostic.http_status], ['Google status', providerDiagnostic.google_status], ['Google code', providerDiagnostic.google_code], ['Reason', providerDiagnostic.google_reason], ['Message', providerDiagnostic.message]].map(([label, value]) => <div key={String(label)}><dt>{String(label)}</dt><dd><StructuredValue value={value} /></dd></div>)}</dl></div>}
      </div><aside className="campaign-detail-aside">
        <div className="campaign-panel-card campaign-qa-card"><span className="campaign-overline">QUALITY REVIEW</span><h3>{qaFeedback.approved === true ? 'Ready for review' : qaFeedback.approved === false ? 'Needs revision' : selected.status === 'failed' ? 'Review not completed' : 'Review pending'}</h3>{qaFeedback.score !== undefined && <div className="campaign-qa-score"><span>Review score</span><strong>{String(qaFeedback.score)}</strong></div>}<div className="campaign-qa-feedback"><StructuredValue value={qaFeedback.feedback} /></div></div>
        <div className="campaign-panel-card campaign-brief-card"><span className="campaign-overline">CAMPAIGN BRIEF</span><h3>Audience & objective</h3><p>{selected.objective}</p><div><span>TARGET AUDIENCE</span><strong>{selected.target_audience}</strong></div></div>
      </aside></div>
    </section>}

    {creating && <div className="modal-backdrop campaign-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving) setCreating(false); }}><form className="campaign-modal" onSubmit={create} aria-labelledby="campaign-form-title" role="dialog" aria-modal="true">
      <div className="campaign-modal-header"><div><span className="campaign-overline">NEW CAMPAIGN</span><h2 id="campaign-form-title">Build a campaign brief</h2><p>Give the AI team enough context to create focused, restaurant-specific work.</p></div><button type="button" className="modal-x" aria-label="Close campaign form" onClick={() => setCreating(false)} disabled={saving}><X size={18} /></button></div>
      <div className="campaign-modal-scroll">
        {saving && <div className="campaign-running-banner"><LoaderCircle className="spin" size={18} /><div><strong>{liveProgress || 'Campaign is starting'}</strong><span>Follow progress below while the team works.</span></div></div>}
        {saving && liveCampaign && <div className="campaign-live-progress"><AgentProgress campaign={liveCampaign} entries={workflowEntries(liveCampaign.workflow_progress)} outputs={liveCampaign.agent_outputs && typeof liveCampaign.agent_outputs === 'object' && !Array.isArray(liveCampaign.agent_outputs) ? liveCampaign.agent_outputs as Record<string, unknown> : {}} /></div>}
        <div className="campaign-form-section"><div className="campaign-form-section-heading"><span>01</span><div><h3>Campaign basics</h3><p>Choose the restaurant and define the goal.</p></div></div><div className="form-grid campaign-form-grid">
          <label className="field field-wide"><span>Restaurant</span><select name="restaurant_id" required>{places.map((restaurant) => <option key={restaurant.id} value={restaurant.id}>{restaurant.name} ? {restaurant.location || restaurant.restaurant_type}</option>)}</select></label>
          <label className="field field-wide"><span>Campaign name</span><input name="name" required minLength={3} maxLength={180} placeholder="e.g. Spring weekday visits" /></label>
          <label className="field field-wide"><span>Objective</span><textarea name="objective" required minLength={8} rows={3} placeholder="What should this campaign achieve?" /></label>
        </div></div>
        <div className="campaign-form-section"><div className="campaign-form-section-heading"><span>02</span><div><h3>Audience & investment</h3><p>Set a clear audience and working budget.</p></div></div><div className="form-grid campaign-form-grid">
          <label className="field field-wide"><span>Target audience</span><input name="target_audience" required maxLength={500} placeholder="e.g. Local families and weekday diners" /></label>
          <label className="field"><span>Budget (USD)</span><input name="budget" type="number" min="1" step="0.01" required placeholder="1200" /></label>
        </div></div>
        <div className="campaign-form-section"><div className="campaign-form-section-heading"><span>03</span><div><h3>Campaign dates</h3><p>Set the planned start and end dates.</p></div></div><div className="form-grid campaign-form-grid campaign-date-grid">
          <label className="field"><span>Start date</span><input name="start_date" type="date" required /></label><label className="field"><span>End date</span><input name="end_date" type="date" required /></label>
        </div></div>
        {problem && <div className="campaign-error" role="alert">{problem}</div>}
      </div>
      <footer className="campaign-modal-footer"><span>{providerStatus ? `Provider: ${providerStatus.provider} (${providerStatus.mode})` : "Provider selected by backend configuration."}</span><div><button type="button" className="button-secondary" onClick={() => setCreating(false)} disabled={saving}>Cancel</button><button className="button-primary" disabled={saving || !places.length}>{saving ? <><LoaderCircle className="spin" size={16} /> Generating…</> : <><Sparkles size={16} /> Generate campaign</>}</button></div></footer>
    </form></div>}
    {editing && <div className="modal-backdrop campaign-modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving) setEditing(null); }}><form className="campaign-modal" onSubmit={saveEdit} role="dialog" aria-modal="true" aria-labelledby="campaign-edit-title"><div className="campaign-modal-header"><div><span className="campaign-overline">CAMPAIGN DETAILS</span><h2 id="campaign-edit-title">Edit campaign</h2><p>Saving changes resets generated work so the brief can be run again.</p></div><button type="button" className="modal-x" aria-label="Close" onClick={() => setEditing(null)}><X size={18} /></button></div><div className="campaign-modal-scroll"><div className="form-grid campaign-form-grid"><label className="field field-wide"><span>Restaurant</span><select name="restaurant_id" defaultValue={editing.restaurant_id}>{places.map((restaurant) => <option key={restaurant.id} value={restaurant.id}>{restaurant.name}</option>)}</select></label><label className="field field-wide"><span>Campaign name</span><input name="name" required minLength={3} maxLength={180} defaultValue={editing.name} /></label><label className="field field-wide"><span>Objective</span><textarea name="objective" required minLength={8} rows={3} defaultValue={editing.objective} /></label><label className="field field-wide"><span>Target audience</span><input name="target_audience" required minLength={3} maxLength={500} defaultValue={editing.target_audience} /></label><label className="field"><span>Budget (USD)</span><input name="budget" type="number" min="0.01" step="0.01" required defaultValue={editing.budget} /></label><label className="field"><span>Start date</span><input name="start_date" type="date" required defaultValue={editing.start_date} /></label><label className="field"><span>End date</span><input name="end_date" type="date" required defaultValue={editing.end_date} /></label></div>{problem && <div className="campaign-error" role="alert">{problem}</div>}</div><footer className="campaign-modal-footer"><span>Generated deliverables will be cleared.</span><div><button type="button" className="button-secondary" onClick={() => setEditing(null)} disabled={saving}>Cancel</button><button className="button-primary" disabled={saving}>{saving ? "Saving…" : "Save changes"}</button></div></footer></form></div>}
    {deleteTarget && <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !saving) setDeleteTarget(null); }}><div className="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="campaign-delete-title"><button className="modal-x" onClick={() => setDeleteTarget(null)} aria-label="Close" disabled={saving}><X size={18} /></button><div className="eyebrow">DELETE CAMPAIGN</div><h2 id="campaign-delete-title">Delete “{deleteTarget.name}”?</h2><p>This permanently removes the campaign and its approval history. This action cannot be undone.</p><div className="dialog-actions"><button className="button-secondary" onClick={() => setDeleteTarget(null)} disabled={saving}>Cancel</button><button className="button-primary" onClick={() => void deleteCampaign()} disabled={saving}>{saving ? "Deleting…" : "Delete campaign"}</button></div></div></div>}
  </div>;
}

function useCampaignData() {
  const [campaigns, setCampaigns] = useState<CampaignData[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void apiFetch(`${API}/campaigns`).then(async (response) => {
      if (!response.ok) throw new Error("Campaign data is unavailable.");
      const data: CampaignData[] = await response.json();
      if (active) setCampaigns(data);
    }).catch((reason: unknown) => { if (active) setError(reason instanceof Error ? reason.message : "Campaign data is unavailable."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);
  return { campaigns, setCampaigns, loading, error };
}

type ApprovalEntry = { id: number; campaign_id: number; decision: string; reviewer: string; notes: string; created_at: string };

function ApprovalsPage() {
  const { campaigns, setCampaigns, loading, error } = useCampaignData();
  const [history, setHistory] = useState<ApprovalEntry[]>([]);
  const [historyError, setHistoryError] = useState("");
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    void apiFetch(`${API}/approvals`).then(async (response) => {
      if (!response.ok) throw new Error("Approval history is unavailable.");
      const data: ApprovalEntry[] = await response.json();
      if (active) setHistory(data);
    }).catch((reason: unknown) => { if (active) setHistoryError(reason instanceof Error ? reason.message : "Approval history is unavailable."); });
    return () => { active = false; };
  }, [refresh]);
  const queue = campaigns.filter((campaign) => campaign.approval_status === "pending_human_review" && ["completed", "needs_revision"].includes(campaign.status));
  async function decide(campaign: CampaignData, decision: "approved" | "rejected") {
    setBusyId(campaign.id); setHistoryError("");
    try {
      const response = await apiFetch(`${API}/approvals/campaigns/${campaign.id}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, notes: notes[campaign.id] || "" }) });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Could not record the approval decision.");
      setCampaigns((items) => items.map((item) => item.id === campaign.id ? { ...item, approval_status: decision } : item));
      setRefresh((value) => value + 1);
    } catch (reason) { setHistoryError(reason instanceof Error ? reason.message : "Could not record the approval decision."); }
    finally { setBusyId(null); }
  }
  return <><div className="welcome-row"><div><div className="eyebrow">GOVERNANCE <span className="eyebrow-dot" /> HUMAN REVIEW</div><h1>Approvals</h1><p className="page-subtitle">Review completed work before it is shared or synced to an external service.</p></div></div>
    {(error || historyError) && <div className="campaign-error" role="alert">{historyError || error}</div>}
    {loading ? <div className="campaign-empty"><LoaderCircle className="spin" size={22} />Loading approval queue…</div> : <div className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">NEEDS YOUR REVIEW</span><h2>{queue.length} pending</h2></div></div>{queue.length ? queue.map((campaign) => {
      const qa = campaign.qa_feedback && typeof campaign.qa_feedback === "object" && !Array.isArray(campaign.qa_feedback) ? campaign.qa_feedback as Record<string, unknown> : {};
      const mayApprove = campaign.status === "completed" && qa.approved === true;
      return <article className="campaign-panel-card" key={campaign.id}><span className="campaign-overline">{campaign.restaurant_name} · {campaign.status === "needs_revision" ? "QA needs revision" : "Quality review passed"}</span><h3>{campaign.name}</h3><p>{campaign.objective}</p><label className="field"><span>Review notes (optional)</span><textarea rows={2} maxLength={4000} value={notes[campaign.id] || ""} onChange={(event) => setNotes((current) => ({ ...current, [campaign.id]: event.target.value }))} /></label><div className="campaign-detail-actions"><button className="button-secondary" disabled={busyId === campaign.id} onClick={() => void decide(campaign, "rejected")}>Reject</button>{mayApprove && <button className="button-primary" disabled={busyId === campaign.id} onClick={() => void decide(campaign, "approved")}>{busyId === campaign.id ? "Saving…" : "Approve"}</button>}</div></article>;
    }) : <div className="campaign-empty"><h3>Nothing needs review</h3><p>Campaign approval appears here after the AI run completes. Only QA-passing work can be approved.</p></div>}</div>}
    <div className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">AUDIT TRAIL</span><h2>Recent decisions</h2></div></div>{history.length ? history.map((entry) => <article className="campaign-history-card" key={entry.id}><div className="campaign-history-mark"><ClipboardCheck size={18} /></div><div className="campaign-history-main"><div className="campaign-history-title-row"><h3>Campaign #{entry.campaign_id}</h3><span className={`campaign-status-pill status-${entry.decision}`}>{entry.decision}</span></div><p>{entry.reviewer} · {new Date(entry.created_at).toLocaleString()}</p>{entry.notes && <p>{entry.notes}</p>}</div></article>) : <div className="campaign-empty">No approval decisions have been recorded.</div>}</div>
  </>;
}

function MetaSocialStudio({ mode }: { mode: "content" | "integrations" }){
  type Post={id:number;restaurant_id:number;platform:string;caption:string;image_url:string;scheduled_at:string;status:string;platform_post_id:string;published_at:string|null;api_error:string};
  type Page={id:string;name:string;instagram:{id:string;username?:string}|null};
  const [restaurants,setRestaurants]=useState<Restaurant[]>([]),[posts,setPosts]=useState<Post[]>([]),[pages,setPages]=useState<Page[]>([]);
  const [status,setStatus]=useState<Record<string,{connected:boolean;status:string;account:string|null;message:string}>&{configured?:boolean;instagram_configured?:boolean;meta_authorized?:boolean;page_selected?:boolean}>({}),[restaurantId,setRestaurantId]=useState(""),[platform,setPlatform]=useState("instagram"),[pageId,setPageId]=useState(""),[igId,setIgId]=useState(""),[caption,setCaption]=useState(""),[image,setImage]=useState(""),[imagePrompt,setImagePrompt]=useState(""),[imageStyle,setImageStyle]=useState("professional_food_photography"),[aspectRatio,setAspectRatio]=useState("1:1"),[schedule,setSchedule]=useState(""),[error,setError]=useState(""),[notice,setNotice]=useState(""),[busy,setBusy]=useState(false);
  async function load(){const [r,p,c]=await Promise.all([apiFetch(`${API}/restaurants`),apiFetch(`${API}/social/posts`),apiFetch(`${API}/social/connections`)]);if(!r.ok||!p.ok||!c.ok)throw Error("Could not load social workspace.");const rs=await r.json(),cs=await c.json();setRestaurants(rs);if(!restaurantId&&rs[0])setRestaurantId(String(rs[0].id));setPosts(await p.json());setStatus(cs);if(cs.meta_authorized&&!cs.page_selected){const x=await apiFetch(`${API}/social/meta/pages`);if(x.ok)setPages(await x.json());}}
  useEffect(()=>{void load().catch(e=>setError(e.message));},[]);
  async function action<T=unknown>(path:string,method="POST",body?:unknown){const r=await apiFetch(`${API}${path}`,{method,headers:body?{"Content-Type":"application/json"}:{},body:body?JSON.stringify(body):undefined});if(!r.ok)throw await readApiError(r,"Social request failed.");return r.status===204?null:await readApiJson<T>(r,"Social request failed.");}
  async function run(fn:()=>Promise<void>){setBusy(true);setError("");setNotice("");try{await fn();setNotice("Your change was saved.");}catch(e){setError(e instanceof Error?e.message:"Request failed");}finally{setBusy(false);}}
  async function upload(file:File){if(file.size>8388608){setError("Image must be 8 MB or smaller.");return;}const f=new FormData();f.append("file",file);const r=await apiFetch(`${API}/restaurants/${restaurantId}/images?kind=food`,{method:"POST",body:f});if(!r.ok){setError("Image upload failed.");return;}const d=await r.json();setImage(`${API.replace(/\/api\/v1\/?$/,"")}${d.url}`);}
  async function generateImage(){await run(async()=>{const d=await action<{image_url:string}>("/social/generate-image","POST",{restaurant_id:Number(restaurantId),platform,prompt:imagePrompt,style:imageStyle,aspect_ratio:aspectRatio});if(!d)throw Error("Image generation returned no result.");setImage(d.image_url);});}
  async function postAction(id:number,actionName:string){await action(`/social/posts/${id}/${actionName}`);await load();}
  return <section className="social-studio"><div className="social-connection-grid">{["facebook","instagram"].map(p=><article className="social-connection" key={p}><div><b>{p}</b><span className={`connection-status ${status[p]?.connected?"is-connected":"is-disconnected"}`}>{status[p]?.connected?`Connected - ${status[p].account||""}`:status[p]?.status?.replaceAll("_"," ")||"Loading"}</span></div><p>{status[p]?.message}</p></article>)}</div>{error&&<div className="inline-error" role="alert">{error}</div>}{notice&&<div className="social-notice success" role="status">{notice}</div>}
  {mode === "integrations" && <div className="social-composer"><h2>Account connections</h2><p>Connection indicators reflect saved Meta authorization and account data returned by the backend.</p>
  <div className="social-composer"><h2>Instagram Unified Login</h2><p>Connect an Instagram Professional account through Meta’s Unified Login configuration. Publishing requires a publicly reachable JPEG image.</p><div className="social-actions"><button className="button-primary" disabled={busy||!status.instagram_configured} onClick={()=>void run(async()=>{const d=await action<{authorization_url:string}>("/social/instagram/connect","GET");if(!d)throw Error("Instagram connection returned no authorization URL.");location.assign(d.authorization_url);})}>{status.instagram?.connected?"Reconnect Instagram":"Connect Instagram"}</button>{status.instagram?.connected&&<button className="button-secondary" disabled={busy} onClick={()=>void run(async()=>{await action("/social/instagram/connect","DELETE");await load();})}>Disconnect Instagram</button>}</div>{!status.instagram_configured&&<p className="profile-muted">Setup required: configure META_APP_ID, META_APP_SECRET, META_INSTAGRAM_UNIFIED_CONFIG_ID, META_INSTAGRAM_REDIRECT_URL, and META_GRAPH_API_VERSION on the backend.</p>}
  <details><summary>Facebook Page connection (legacy)</summary><p>Connect Facebook separately to publish to Pages and optionally use a linked Instagram account.</p><div className="social-actions"><button className="button-primary" disabled={busy||!status.configured} onClick={()=>void run(async()=>{const d=await action<{authorization_url:string}>("/social/meta/connect","GET");if(!d)throw Error("Facebook connection returned no authorization URL.");location.assign(d.authorization_url);})}>Connect Facebook</button>{status.meta_authorized&&<button className="button-secondary" disabled={busy} onClick={()=>void run(async()=>{await action("/social/meta/connect","DELETE");setPages([]);await load();})}>Disconnect Facebook</button>}</div>{!status.configured&&<p className="profile-muted">Setup required: configure META_APP_ID, META_APP_SECRET, META_REDIRECT_URL, and META_GRAPH_API_VERSION on the backend.</p>}
  {pages.length>0&&<div className="social-form-grid"><label className="field"><span>Facebook Page</span><select value={pageId} onChange={e=>{setPageId(e.target.value);setIgId(pages.find(x=>x.id===e.target.value)?.instagram?.id||"");}}><option value="">Choose a Page</option>{pages.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select></label><label className="field"><span>Linked Instagram Professional account</span><select value={igId} onChange={e=>setIgId(e.target.value)}><option value="">Facebook only</option>{pages.find(x=>x.id===pageId)?.instagram&&<option value={pages.find(x=>x.id===pageId)?.instagram?.id}>{pages.find(x=>x.id===pageId)?.instagram?.username||"Linked Instagram account"}</option>}</select></label><button className="button-primary" disabled={busy||!pageId} onClick={()=>void run(async()=>{await action("/social/meta/select","POST",{page_id:pageId,instagram_id:igId});await load();})}>Save selection</button></div>}</details></div></div>}
  {mode === "content" && <><div className="social-composer"><h2>Create a post</h2><p>Choose a platform, draft or generate a caption and image, preview them together, then save. Approval is required before publishing.</p><div className="social-form-grid"><label className="field"><span>Restaurant</span><select value={restaurantId} onChange={e=>setRestaurantId(e.target.value)}>{restaurants.map(r=><option value={r.id} key={r.id}>{r.name}</option>)}</select></label><label className="field"><span>Platform</span><select value={platform} onChange={e=>setPlatform(e.target.value)}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label><label className="field field-wide"><span>Caption</span><textarea rows={4} value={caption} onChange={e=>setCaption(e.target.value)}/></label><label className="field field-wide"><span>Optional image prompt</span><textarea rows={2} maxLength={1000} value={imagePrompt} onChange={e=>setImagePrompt(e.target.value)} placeholder="Describe the dish, setting, lighting, or campaign idea…" /></label><label className="field"><span>Image style</span><select value={imageStyle} onChange={e=>setImageStyle(e.target.value)}><option value="professional_food_photography">Professional Food Photography</option><option value="cinematic">Cinematic</option><option value="minimalist">Minimalist</option><option value="luxury_restaurant">Luxury Restaurant</option><option value="instagram_marketing">Instagram Marketing</option></select></label><label className="field"><span>Aspect ratio</span><select value={aspectRatio} onChange={e=>setAspectRatio(e.target.value)}><option value="1:1">Square 1:1</option><option value="4:5">Portrait 4:5</option><option value="16:9">Landscape 16:9</option></select></label><label className="field"><span>Or attach an image</span><input type="file" accept={platform==="instagram"?"image/jpeg":"image/jpeg,image/png,image/webp,image/gif"} onChange={e=>{if(e.target.files?.[0])void upload(e.target.files[0]);}}/>{platform==="instagram"&&<small>Instagram posts require JPEG. AI generated images are converted for publishing.</small>}</label><label className="field"><span>Schedule</span><input type="datetime-local" value={schedule} onChange={e=>setSchedule(e.target.value)}/></label></div>{image&&<article className="social-post-preview"><b>{platform} preview</b><img className="social-image-preview" src={image} alt="Generated social post preview"/><p>{caption||"Your caption preview will appear here."}</p></article>}<div className="social-actions"><button className="button-secondary" disabled={busy||!restaurantId} onClick={()=>void run(async()=>{const result=await action<{caption:string;provider:string;mode:string}>("/social/generate-caption","POST",{restaurant_id:Number(restaurantId),platform,caption});if(!result)throw Error("Caption generation returned no result.");setCaption(result.caption||"");setNotice(`Caption generated with ${result.provider} (${result.mode}).`);})}>Generate caption</button><button className="button-secondary" disabled={busy||!restaurantId} onClick={()=>void generateImage()}>{image?"Regenerate AI image":"Generate AI Image"}</button><button className="button-primary" disabled={busy||!restaurantId||!caption.trim()} onClick={()=>void run(async()=>{await action("/social/posts","POST",{restaurant_id:Number(restaurantId),platform,caption,image_url:image,scheduled_at:schedule?new Date(schedule).toISOString():""});setCaption("");setImage("");setSchedule("");await load();})}>Save draft</button></div></div>
  <div className="social-drafts"><h2>Saved posts</h2>{posts.length?posts.map(p=><article className="social-draft" key={p.id}><div>{p.image_url&&<img className="social-image-preview" src={p.image_url} alt="Post image"/>}<b>{p.platform} - {p.status.replaceAll("_"," ")}</b><span>{p.scheduled_at&&new Date(p.scheduled_at).toLocaleString()} {p.published_at&&`Published ${new Date(p.published_at).toLocaleString()}`}</span><p>{p.caption}</p>{p.platform_post_id&&<span>Meta post ID: {p.platform_post_id}</span>}{p.api_error&&<p className="inline-error">{p.api_error}</p>}<div className="social-actions">{["draft","failed"].includes(p.status)&&<button className="button-secondary" disabled={busy} onClick={()=>void run(()=>postAction(p.id,"approve"))}>Approve</button>}{p.status==="approved"&&!p.scheduled_at&&<button className="button-primary" disabled={busy} onClick={()=>void run(()=>postAction(p.id,"publish"))}>Publish now</button>}{p.status==="approved"&&p.scheduled_at&&<button className="button-primary" disabled={busy} onClick={()=>void run(()=>postAction(p.id,"schedule"))}>Approve & schedule</button>}<a className="button-secondary" href={`${API}/social/posts/${p.id}/export`} target="_blank" rel="noreferrer">Export</a>{["draft","failed","approved","scheduled"].includes(p.status)&&<button className="button-secondary" disabled={busy} onClick={()=>void run(async()=>{await action(`/social/posts/${p.id}`,"DELETE");await load();})}>Delete draft</button>}</div></div></article>):<p className="profile-muted">No saved posts yet.</p>}</div></>}
  </section>;
}

function SocialMediaPage() {
  return <><div className="welcome-row"><div><div className="eyebrow">ENGAGEMENT <span className="eyebrow-dot" /> CHANNELS</div><h1>Social media</h1><p className="page-subtitle">Create platform-specific content, save drafts, and review publishing status.</p></div></div><MetaSocialStudio mode="content" /></>;
}

function IntegrationsPage() {
  return <><div className="welcome-row"><div><div className="eyebrow">ADMINISTRATION <span className="eyebrow-dot" /> CONNECTED APPS</div><h1>Integrations</h1><p className="page-subtitle">Manage Meta authorization, Facebook Pages, and linked Instagram accounts.</p></div></div><MetaSocialStudio mode="integrations" /></>;
}

function ContentStudioPage() {
  const { campaigns, loading, error } = useCampaignData();
  const deliverables = campaigns.flatMap((campaign) => {
    const outputs = campaign.agent_outputs && typeof campaign.agent_outputs === "object" && !Array.isArray(campaign.agent_outputs)
      ? campaign.agent_outputs as Record<string, unknown> : {};
    return ["Content Creator", "SEO", "Social Media"].filter((agent) => outputs[agent] !== undefined)
      .map((agent) => ({ campaign, agent, output: outputs[agent] }));
  });
  return <><div className="welcome-row"><div><div className="eyebrow">CREATE <span className="eyebrow-dot" /> CAMPAIGN DELIVERABLES</div><h1>Content studio</h1><p className="page-subtitle">Create and export drafts here. Generate real campaign images with Gemini when live Gemini is configured.</p></div></div><DesignerStudio /><SocialStudio />
    {error && <div className="campaign-error" role="alert">{error}</div>}
    {loading ? <div className="campaign-empty"><LoaderCircle className="spin" size={22} />Loading campaign content…</div> : deliverables.length ? <div className="campaign-detail-grid">{deliverables.map(({ campaign, agent, output }) => <article className="campaign-panel-card" key={`${campaign.id}-${agent}`}><span className="campaign-overline">{agent} · {campaign.name} · {campaign.approval_status.replaceAll("_", " ")}</span><h3>{campaign.restaurant_name}</h3><StructuredValue value={output} /></article>)}</div> : <div className="campaign-empty"><div className="campaign-empty-icon"><WandSparkles size={23} /></div><h3>Your content studio is ready</h3><p>Create a campaign to bring generated copy and channel ideas here. Nothing is published automatically.</p></div>}
  </>;
}

function DesignerStudio() {
  type DesignerExecution = {
    status: string;
    mode: string;
    output: Record<string, unknown>;
    error: string;
  };
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [restaurantId, setRestaurantId] = useState("");
  const [brief, setBrief] = useState("Create an appetizing restaurant campaign image based on the real menu and brand.");
  const [platform, setPlatform] = useState("instagram");
  const [execution, setExecution] = useState<DesignerExecution | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    void apiFetch(`${API}/restaurants`).then(async (response) => {
      if (!response.ok) throw await readApiError(response, "Could not load restaurants.");
      const items = await readApiJson<Restaurant[]>(response, "Could not load restaurants.");
      setRestaurants(items);
      if (items[0]) setRestaurantId(String(items[0].id));
    }).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Could not load restaurants."));
  }, []);

  async function generate() {
    const restaurant = restaurants.find((item) => item.id === Number(restaurantId));
    if (!restaurant) return;
    setBusy(true);
    setError("");
    try {
      const response = await apiFetch(`${API}/agents/designer/execute`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ restaurant_id: restaurant.id, inputs: { brief, platform, brand_tone: restaurant.brand_tone || "welcoming" } }),
      });
      if (!response.ok) throw await readApiError(response, "Could not generate the campaign image.");
      const result = await readApiJson<DesignerExecution>(response, "Could not generate the campaign image.");
      setExecution(result);
      if (result.status !== "completed") throw new Error(result.error || String(result.output.provider_status || "Image generation failed."));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Image generation failed. Retry the Designer agent.");
    } finally {
      setBusy(false);
    }
  }

  const imageUrl = execution?.output.image_generated === true && typeof execution.output.image_url === "string"
    ? execution.output.image_url : "";
  const imagePrompt = Array.isArray(execution?.output.image_prompts)
    ? execution.output.image_prompts.find((item): item is string => typeof item === "string" && Boolean(item.trim())) : "";
  const providerStatus = typeof execution?.output.provider_status === "string" ? execution.output.provider_status : "";
  const simulation = execution?.mode === "mock";

  return <section className="campaign-panel-card designer-studio" aria-labelledby="designer-studio-title">
    <span className="campaign-overline">IMAGE DESIGN</span>
    <h2 id="designer-studio-title">Generate a campaign image</h2>
    <p>Gemini creates and saves the image from the Designer agent’s prompt. Simulation mode returns a prompt only.</p>
    <div className="form-grid campaign-form-grid">
      <label className="field"><span>Restaurant</span><select value={restaurantId} onChange={(event) => setRestaurantId(event.target.value)} disabled={!restaurants.length}><option value="">Choose a restaurant</option>{restaurants.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select></label>
      <label className="field"><span>Platform</span><select value={platform} onChange={(event) => setPlatform(event.target.value)}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label>
      <label className="field field-wide"><span>Creative direction</span><textarea rows={3} maxLength={5000} value={brief} onChange={(event) => setBrief(event.target.value)} /></label>
    </div>
    {error && <div className="campaign-error" role="alert">{error}</div>}
    {providerStatus && <p role="status" className="profile-muted">{String(providerStatus)}</p>}
    {imagePrompt && <details><summary>Designer image prompt</summary><p>{imagePrompt}</p></details>}
    {imageUrl && <figure className="social-post-preview"><img className="social-image-preview" src={imageUrl} alt="AI-generated restaurant campaign image" /><figcaption>Generated by Gemini and saved to this workspace.</figcaption></figure>}
    {execution && !imageUrl && simulation && <p role="status">No actual image was generated in Simulation mode.</p>}
    <div className="campaign-detail-actions"><button className="button-primary" disabled={busy || !restaurantId} onClick={() => void generate()}>{busy ? <><LoaderCircle className="spin" size={16} /> Generating image…</> : imageUrl ? "Generate another image" : execution && !simulation ? "Retry image generation" : "Generate campaign image"}</button></div>
  </section>;
}

function SocialStudio(){
  const [restaurants,setRestaurants]=useState<Restaurant[]>([]); const [posts,setPosts]=useState<{id:number;restaurant_id:number;platform:string;caption:string;image_url:string;scheduled_at:string;status:string}[]>([]);
  const [connections,setConnections]=useState<Record<string,{connected:boolean;status:string;account:string|null;message:string}>>({}); const [restaurantId,setRestaurantId]=useState(""); const [platform,setPlatform]=useState("instagram"); const [caption,setCaption]=useState(""); const [schedule,setSchedule]=useState(""); const [image,setImage]=useState(""); const [imagePrompt,setImagePrompt]=useState(""); const [imageStyle,setImageStyle]=useState("professional_food_photography"); const [aspectRatio,setAspectRatio]=useState("1:1"); const [busy,setBusy]=useState(false); const [error,setError]=useState("");
  async function load(){const [r,p,c]=await Promise.all([apiFetch(`${API}/restaurants`),apiFetch(`${API}/social/posts`),apiFetch(`${API}/social/connections`)]);if(!r.ok||!p.ok||!c.ok)throw new Error("Could not load social workspace.");const rs=await r.json();setRestaurants(rs);if(!restaurantId&&rs[0])setRestaurantId(String(rs[0].id));setPosts(await p.json());setConnections(await c.json());}
  useEffect(()=>{void load().catch(e=>setError(e.message));},[]);
  async function generate(){setBusy(true);setError("");try{const res=await apiFetch(`${API}/social/generate-caption`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({restaurant_id:Number(restaurantId),platform,caption})});if(!res.ok)throw await readApiError(res,"Could not generate caption.");const d=await readApiJson<{caption:string}>(res,"Could not generate caption.");setCaption(d.caption);}catch(e){setError(e instanceof Error?e.message:"Caption generation failed");}finally{setBusy(false);}}
  async function generateImage(){setBusy(true);setError("");try{const res=await apiFetch(`${API}/social/generate-image`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({restaurant_id:Number(restaurantId),platform,prompt:imagePrompt,style:imageStyle,aspect_ratio:aspectRatio})});if(!res.ok)throw await readApiError(res,"Could not generate image.");const d=await readApiJson<{image_url:string}>(res,"Could not generate image.");setImage(d.image_url);}catch(e){setError(e instanceof Error?e.message:"Image generation failed");}finally{setBusy(false);}}
  async function save(){setBusy(true);setError("");try{const res=await apiFetch(`${API}/social/posts`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({restaurant_id:Number(restaurantId),platform,caption,image_url:image,scheduled_at:schedule?new Date(schedule).toISOString():""})});if(!res.ok)throw new Error("Could not save social draft.");setCaption("");setSchedule("");setImage("");await load();}catch(e){setError(e instanceof Error?e.message:"Could not save draft");}finally{setBusy(false);}}
  async function upload(file:File){if(file.size>8388608){setError("Image must be 8 MB or smaller.");return;}const form=new FormData();form.append("file",file);const res=await apiFetch(`${API}/restaurants/${restaurantId}/images?kind=food`,{method:"POST",body:form});if(!res.ok){setError("Image upload failed.");return;}const d=await res.json();setImage(`${API.replace(/\/api\/v1\/?$/,"")}${d.url}`);}
  return <section className="social-studio"><div className="social-connection-grid">{["instagram","facebook"].map(p=><article className="social-connection" key={p}><div><b>{p[0].toUpperCase()+p.slice(1)}</b><span className="connection-status">{connections[p]?.connected?"Connected":"Not connected"}</span></div><p>{connections[p]?.message||"Checking platform configuration…"}</p></article>)}</div><div className="social-composer"><div><h2>Social post</h2><p>Generate a caption and image independently, preview them together, then save a draft.</p></div><div className="social-form-grid"><label className="field"><span>Restaurant</span><select value={restaurantId} onChange={e=>setRestaurantId(e.target.value)}>{restaurants.map(r=><option value={r.id} key={r.id}>{r.name}</option>)}</select></label><label className="field"><span>Platform</span><select value={platform} onChange={e=>setPlatform(e.target.value)}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label><label className="field field-wide"><span>Caption</span><textarea rows={5} value={caption} onChange={e=>setCaption(e.target.value)} placeholder="Write a caption or generate one from restaurant details and menu items…" /></label><label className="field field-wide"><span>Optional image prompt</span><textarea rows={2} maxLength={1000} value={imagePrompt} onChange={e=>setImagePrompt(e.target.value)} placeholder="Describe the dish, setting, lighting, or campaign idea…" /></label><label className="field"><span>Image style</span><select value={imageStyle} onChange={e=>setImageStyle(e.target.value)}><option value="professional_food_photography">Professional Food Photography</option><option value="cinematic">Cinematic</option><option value="minimalist">Minimalist</option><option value="luxury_restaurant">Luxury Restaurant</option><option value="instagram_marketing">Instagram Marketing</option></select></label><label className="field"><span>Aspect ratio</span><select value={aspectRatio} onChange={e=>setAspectRatio(e.target.value)}><option value="1:1">Square 1:1</option><option value="4:5">Portrait 4:5</option><option value="16:9">Landscape 16:9</option></select></label><label className="field"><span>Or attach an image</span><input type="file" accept="image/jpeg,image/png,image/webp,image/gif" onChange={e=>{const f=e.target.files?.[0];if(f)void upload(f);}} /></label><label className="field"><span>Schedule (optional)</span><input type="datetime-local" value={schedule} onChange={e=>setSchedule(e.target.value)} /></label></div>{image&&<div className="social-post-preview"><b>{platform[0].toUpperCase()+platform.slice(1)} preview</b><img className="social-image-preview" src={image} alt="Generated social post preview"/><p>{caption||"Your caption preview will appear here."}</p></div>}{error&&<div className="inline-error" role="alert">{error}</div>}<div className="social-actions"><button className="button-secondary" disabled={busy||!restaurantId} onClick={()=>void generate()}><Sparkles size={15}/>Generate caption</button><button className="button-secondary" disabled={busy||!restaurantId} onClick={()=>void generateImage()}><WandSparkles size={15}/>{image?"Regenerate AI image":"Generate AI Image"}</button><button className="button-primary" disabled={busy||!restaurantId||!caption.trim()} onClick={()=>void save()}>{schedule?"Save scheduled draft":"Save draft"}</button></div><p className="profile-muted">AI images are saved privately to your workspace. Drafts are managed here; open Social Media to approve and publish them through Meta.</p></div><div className="social-drafts"><h2>Saved drafts</h2>{posts.length?posts.map(post=><article className="social-draft" key={post.id}><div>{post.image_url&&<img className="social-image-preview" src={post.image_url} alt="Saved social post"/>}<b>{restaurants.find(r=>r.id===post.restaurant_id)?.name||"Restaurant"} · {post.platform}</b><span>{post.status.replaceAll("_"," ")}{post.scheduled_at?` · ${new Date(post.scheduled_at).toLocaleString()}`:""}</span><p>{post.caption}</p></div><a className="button-secondary" href={`${API}/social/posts/${post.id}/export`} target="_blank" rel="noreferrer">Export</a></article>):<p className="profile-muted">No saved social drafts yet.</p>}</div></section>;
}

function AnalyticsPage() {
  const { campaigns, loading, error } = useCampaignData();
  const completed = campaigns.filter((campaign) => campaign.status === "completed");
  const pending = campaigns.filter((campaign) => campaign.status === "completed" && campaign.approval_status === "pending_human_review").length;
  const approved = campaigns.filter((campaign) => campaign.approval_status === "approved").length;
  const plans = completed.flatMap((campaign) => {
    const outputs = campaign.agent_outputs && typeof campaign.agent_outputs === "object" && !Array.isArray(campaign.agent_outputs) ? campaign.agent_outputs as Record<string, unknown> : {};
    const analytics = outputs.Analytics && typeof outputs.Analytics === "object" && !Array.isArray(outputs.Analytics) ? outputs.Analytics as Record<string, unknown> : {};
    return Array.isArray(analytics.measurement_plan) ? [{ campaign, plan: analytics.measurement_plan }] : [];
  });
  return <><div className="welcome-row"><div><div className="eyebrow">INSIGHTS <span className="eyebrow-dot" /> WORKSPACE DATA</div><h1>Analytics</h1><p className="page-subtitle">Operational metrics and measurement plans from saved campaign runs.</p></div></div>
    {error && <div className="campaign-error" role="alert">{error}</div>}
    {loading ? <div className="campaign-empty"><LoaderCircle className="spin" size={22} />Loading analytics…</div> : <><div className="analytics-small-grid"><div className="panel analytics-small"><span>CAMPAIGNS</span><b>{campaigns.length}</b><i>Saved runs in this account</i></div><div className="panel analytics-small"><span>AWAITING REVIEW</span><b>{pending}</b><i>Completed campaigns needing human approval</i></div><div className="panel analytics-small"><span>APPROVED</span><b>{approved}</b><i>Current approval decisions</i></div></div><div className="campaign-history-section"><div className="campaign-history-header"><div><span className="campaign-overline">MEASUREMENT PLANS</span><h2>How to measure campaign work</h2><p>These are AI-generated plans, not connected performance results.</p></div></div>{plans.length ? plans.map(({ campaign, plan }) => <article className="campaign-panel-card" key={campaign.id}><span className="campaign-overline">{campaign.name} · {campaign.restaurant_name}</span><StructuredValue value={plan} /></article>) : <div className="campaign-empty"><h3>No measurement plans yet</h3><p>Completed campaign runs will show the Analytics agent’s measurement plan here. Live reach and engagement integrations are not connected.</p></div>}</div></>}
  </>;
}

async function downloadWorkspaceFile(path: string, filename: string) {
  const response = await apiFetch(`${API}${path}`);
  if (!response.ok) throw new Error("Could not download the requested file.");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a"); link.href = url; link.download = filename;
  document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function ReportsPage() {
  const { campaigns, loading, error } = useCampaignData();
  const [problem, setProblem] = useState("");
  async function download(campaign: CampaignData, kind: "export.csv" | "email-draft.eml") {
    setProblem("");
    try { await downloadWorkspaceFile(`/approvals/campaigns/${campaign.id}/${kind}`, `campaign-${campaign.id}-${kind === "export.csv" ? "report.csv" : "briefing-draft.eml"}`); }
    catch (reason) { setProblem(reason instanceof Error ? reason.message : "Download failed."); }
  }
  return <><div className="welcome-row"><div><div className="eyebrow">INSIGHTS <span className="eyebrow-dot" /> EXPORTS</div><h1>Reports</h1><p className="page-subtitle">Download campaign ledgers and draft briefings for human review.</p></div></div>
    {(error || problem) && <div className="campaign-error" role="alert">{problem || error}</div>}
    {loading ? <div className="campaign-empty"><LoaderCircle className="spin" size={22} />Loading reports…</div> : campaigns.length ? <div className="campaign-history-list">{campaigns.map((campaign) => <article className="campaign-history-card" key={campaign.id}><div className="campaign-history-mark"><FileText size={19} /></div><div className="campaign-history-main"><div className="campaign-history-title-row"><h3>{campaign.name}</h3><span className={`campaign-status-pill status-${campaign.status}`}><i />{campaignStatusLabel(campaign.status)}</span></div><p>{campaign.restaurant_name} · {campaign.approval_status.replaceAll("_", " ")}</p></div><div className="campaign-detail-actions"><button className="button-secondary" onClick={() => void download(campaign, "export.csv")}>CSV</button><button className="button-secondary" onClick={() => void download(campaign, "email-draft.eml")}>Email draft</button></div></article>)}</div> : <div className="campaign-empty"><h3>No reports yet</h3><p>Campaign exports will appear here once you have created a campaign.</p></div>}
    <p className="page-subtitle">Email files are drafts only. The platform does not send email automatically.</p>
  </>;
}

function SettingsPage({ email, fullName, role, onLogout }: { email: string; fullName: string; role: string; onLogout: () => void }) {
  const { status, statusError } = useProviderStatus();
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState(fullName);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState("");
  async function saveProfile(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setMessage(""); setProblem("");
    try {
      const response = await apiFetch(`${API}/auth/profile`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ full_name: name }) });
      if (!response.ok) throw await readApiError(response, "Could not update your profile.");
      setMessage("Profile updated.");
    } catch (reason) { setProblem(reason instanceof Error ? reason.message : "Could not update your profile."); }
    finally { setSaving(false); }
  }
  async function changePassword(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setMessage(""); setProblem("");
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const currentPassword = String(form.get("current_password") || "");
    const newPassword = String(form.get("new_password") || "");
    const confirmPassword = String(form.get("confirm_password") || "");
    if (newPassword !== confirmPassword) { setProblem("The new password confirmation does not match."); setSaving(false); return; }
    try {
      const response = await apiFetch(`${API}/auth/password`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }) });
      if (!response.ok) { const body = await response.json().catch(() => ({})); throw new Error(typeof body.detail === "string" ? body.detail : "Could not change the password."); }
      formElement.reset(); setMessage("Password updated. Other active sessions have been signed out.");
    } catch (reason) { setProblem(reason instanceof Error ? reason.message : "Could not change the password."); }
    finally { setSaving(false); }
  }
  return <><div className="welcome-row"><div><div className="eyebrow">ACCOUNT <span className="eyebrow-dot" /> SECURITY</div><h1>Settings</h1><p className="page-subtitle">Manage your profile, account access, and server-managed AI configuration.</p></div></div><div className="campaign-panel-card"><span className="campaign-overline">SIGNED-IN ACCOUNT</span><h3>{email}</h3><p>Current role: {role.replaceAll("_", " ").toLowerCase()}</p><button className="button-secondary" onClick={onLogout}>Sign out</button></div><form className="campaign-panel-card" onSubmit={saveProfile}><span className="campaign-overline">PROFILE</span><h3>Personal information</h3><label className="field"><span>Full name</span><input value={name} onChange={(event) => setName(event.target.value)} maxLength={160} required /></label><button className="button-primary" disabled={saving}>{saving ? "Saving…" : "Save profile"}</button></form><form className="campaign-panel-card" onSubmit={changePassword}><span className="campaign-overline">PASSWORD</span><h3>Change your password</h3><label className="field"><span>Current password</span><input name="current_password" type="password" autoComplete="current-password" required /></label><label className="field"><span>New password (12 characters minimum)</span><input name="new_password" type="password" autoComplete="new-password" minLength={12} maxLength={1024} required /></label><label className="field"><span>Confirm new password</span><input name="confirm_password" type="password" autoComplete="new-password" minLength={12} required /></label>{message && <p role="status">{message}</p>}{problem && <div className="campaign-error" role="alert">{problem}</div>}<button className="button-primary" disabled={saving}>{saving ? "Updating…" : "Update password"}</button></form><div className="campaign-panel-card"><span className="campaign-overline">AI PROVIDER</span>{statusError && <p role="alert">{statusError}</p>}{status ? <><h3>{status.provider} · {status.mode}</h3><p>Model: {status.model || "not specified"}. Credentials are managed by the backend and are never shown here.</p>{status.configured ? <p role="status">{status.credential_required ? "API key is configured." : "Mock provider is ready; it does not make network calls or represent live AI generation."}</p> : <div className="campaign-error" role="alert">{status.provider} is selected but its API key is missing. Set {status.provider === "gemini" ? "GEMINI_API_KEY" : "OPENAI_API_KEY"} in backend/.env and restart the API.</div>}</> : !statusError && <p>Checking backend provider configuration…</p>}</div></>;
}



