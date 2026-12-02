"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, Check, ChevronDown, ClipboardList, Copy, LoaderCircle, Plus, RefreshCw, Users, WandSparkles } from "lucide-react";
import { API, apiFetch, readApiError, readApiJson } from "@/lib/api";

export type WorkforceRestaurant = { id: number; name: string; location?: string };
type Context = { restaurant_id: number; role: string; employee_id: number | null; branch_id: number | null; permissions: string[]; permission_catalog?: Record<string, string[]> };
type Branch = { id: number; restaurant_id: number; name: string; address: string; status: string };
type Employee = { id: number; restaurant_id: number; branch_id: number | null; branch_name: string | null; user_id: number | null; full_name: string; email: string; job_title: string; profile: Record<string, string>; role: string; permissions: string[]; status: string; assigned_agents: { id: number; slug: string; name: string }[]; assigned_tasks: number; invite_expires_at: string | null; activity_history: { action: string; entity_type: string; created_at: string; details: Record<string, unknown> }[] };
type Agent = { id: number | null; slug: string; name: string; description: string; role: string; responsibilities: string[]; status: "active" | "paused" | "disabled"; permissions: string[]; approval_required: boolean; approval_actions: string[]; assigned_employees: { id: number; is_primary: boolean }[]; primary_employee_id: number | null; execution_count: number; execution_stats: { completed: number; failed: number }; task_count: number; completed_tasks: number };
type AgentDraft = Pick<Agent, "name" | "description" | "role" | "status" | "approval_required"> & { responsibilities_text: string; permissions: string[]; approval_actions: string[] };
type Task = { id: number; restaurant_id: number; branch_id: number | null; agent_id: number | null; agent_slug: string | null; employee_id: number | null; employee_name: string | null; title: string; description: string; action_type: string; priority: string; status: string; due_at: string | null; requires_approval: boolean; created_at: string; completed_at: string | null; comments?: { id: number; body: string; author_user_id: number | null; author_employee_id: number | null; author_agent_id: number | null; created_at: string }[]; approvals?: { id: number; decision: string; notes: string; created_at: string }[] };
type ActivityItem = { id: number; entity_type: string; entity_id: number; action: string; details: Record<string, unknown>; created_at: string; actor_employee_id: number | null; actor_agent_id: number | null };

async function getJson<T>(path: string): Promise<T> {
  const response = await apiFetch(`${API}${path}`);
  if (!response.ok) throw await readApiError(response, "Could not load workforce data.");
  return readApiJson<T>(response, "Could not load workforce data.");
}

async function sendJson<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await apiFetch(`${API}${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw await readApiError(response, "Could not save workforce changes.");
  return response.status === 204 ? (undefined as T) : readApiJson<T>(response, "Could not save workforce changes.");
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="field workforce-field"><span>{label}</span>{children}</label>;
}

function Header({ eyebrow, title, subtitle, action }: { eyebrow: string; title: string; subtitle: string; action?: React.ReactNode }) {
  return <div className="welcome-row workforce-header"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p className="page-subtitle">{subtitle}</p></div>{action}</div>;
}

function RestaurantPicker({ restaurants, value, onChange }: { restaurants: WorkforceRestaurant[]; value: string; onChange: (value: string) => void }) {
  return <Field label="Restaurant"><select value={value} onChange={(event) => onChange(event.target.value)} required><option value="">Choose a restaurant</option>{restaurants.map((restaurant) => <option key={restaurant.id} value={restaurant.id}>{restaurant.name}{restaurant.location ? ` · ${restaurant.location}` : ""}</option>)}</select></Field>;
}

export function EmployeeManagementPage({ restaurants }: { restaurants: WorkforceRestaurant[] }) {
  const [restaurantId, setRestaurantId] = useState("");
  const [context, setContext] = useState<Context | null>(null);
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [branches, setBranches] = useState<Branch[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [invitationToken, setInvitationToken] = useState("");
  const [acceptToken, setAcceptToken] = useState("");
  const [branchName, setBranchName] = useState("");
  const [branchAddress, setBranchAddress] = useState("");
  const [invite, setInvite] = useState({ full_name: "", email: "", job_title: "", bio: "", role: "employee", branch_id: "" });

  const load = useCallback(async () => {
    if (!restaurantId) return;
    setLoading(true); setError("");
    try {
      const params = `?restaurant_id=${restaurantId}`;
      const [nextContext, nextEmployees, nextBranches] = await Promise.all([
        getJson<Context>(`/workforce/context${params}`),
        getJson<Employee[]>(`/workforce/employees${params}`),
        getJson<Branch[]>(`/workforce/branches${params}`),
      ]);
      setContext(nextContext); setEmployees(nextEmployees); setBranches(nextBranches);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not load employees."); }
    finally { setLoading(false); }
  }, [restaurantId]);

  useEffect(() => { if (!restaurantId && restaurants[0]) setRestaurantId(String(restaurants[0].id)); }, [restaurantId, restaurants]);
  useEffect(() => { void load(); }, [load]);
  const canManage = context?.permissions.includes("employees.manage") ?? false;

  async function inviteEmployee(event: React.FormEvent) {
    event.preventDefault(); setSaving(true); setError(""); setNotice(""); setInvitationToken("");
    try {
      const { bio, ...inviteFields } = invite;
      const result = await sendJson<Employee & { invitation_token: string; invitation_expires_at: string; invitation_email_sent?: boolean }>(
        `/workforce/employees?restaurant_id=${restaurantId}`, "POST", {
          ...inviteFields, branch_id: invite.branch_id ? Number(invite.branch_id) : null,
          profile: bio.trim() ? { bio: bio.trim() } : {},
        });
      setInvitationToken(result.invitation_token);
      setNotice(result.invitation_email_sent ? `Invitation email sent to ${result.email}. It expires ${new Date(result.invitation_expires_at).toLocaleString()}.` : `Invitation created for ${result.email}, but email delivery is not configured. Copy the one-time token and share it securely. It expires ${new Date(result.invitation_expires_at).toLocaleString()}.`);
      setInvite({ full_name: "", email: "", job_title: "", bio: "", role: "employee", branch_id: "" });
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not invite employee."); }
    finally { setSaving(false); }
  }

  async function createBranch(event: React.FormEvent) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      await sendJson<Branch>(`/workforce/branches?restaurant_id=${restaurantId}`, "POST", { name: branchName, address: branchAddress });
      setBranchName(""); setBranchAddress(""); setNotice("Branch added."); await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not add branch."); }
    finally { setSaving(false); }
  }

  async function acceptInvitation(event: React.FormEvent) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      const accepted = await sendJson<Employee>("/workforce/invitations/accept", "POST", { token: acceptToken.trim() });
      setAcceptToken(""); setNotice(`You joined ${restaurants.find((item) => item.id === accepted.restaurant_id)?.name || "the restaurant"} as ${accepted.role.replaceAll("_", " ")}.`);
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not accept invitation."); }
    finally { setSaving(false); }
  }

  async function changeEmployee(employee: Employee, patch: Record<string, unknown>) {
    setSaving(true); setError(""); setNotice("");
    try { await sendJson(`/workforce/employees/${employee.id}`, "PATCH", patch); setNotice("Employee details saved."); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Could not update employee."); }
    finally { setSaving(false); }
  }

  async function disableEmployee(employee: Employee) {
    setSaving(true); setError(""); setNotice("");
    try { await sendJson(`/workforce/employees/${employee.id}`, "DELETE"); setNotice(`${employee.full_name} was removed from this workspace.`); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Could not remove employee."); }
    finally { setSaving(false); }
  }

  async function resendInvitation(employee: Employee) {
    setSaving(true); setError(""); setNotice(""); setInvitationToken("");
    try {
      const result = await sendJson<Employee & { invitation_token: string; invitation_expires_at: string; invitation_email_sent?: boolean }>(`/workforce/employees/${employee.id}/resend-invitation`, "POST", {});
      setInvitationToken(result.invitation_token);
      setNotice(result.invitation_email_sent ? `A new invitation was emailed to ${result.email}.` : `Email delivery is not configured. Share the newly generated token with ${result.email}.`);
      await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not resend invitation."); }
    finally { setSaving(false); }
  }

  return <div className="workforce-page">
    <Header eyebrow="PEOPLE & ACCESS" title="Employees" subtitle="Manage restaurant memberships, role access, branches, invitations, and each employee’s AI-agent and task workload." />
    <section className="panel workforce-toolbar"><RestaurantPicker restaurants={restaurants} value={restaurantId} onChange={setRestaurantId} />
      <div className="workforce-toolbar-meta"><span className="workforce-role-chip">{context?.role?.replaceAll("_", " ") || "Loading access"}</span><button className="button-secondary" type="button" onClick={() => void load()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    </section>
    {error && <div className="campaign-error" role="alert">{error}</div>}{notice && <div className="workforce-notice" role="status">{notice}</div>}
    {invitationToken && <section className="panel workforce-token"><div><b>One-time invitation token</b><p>It is shown only now. Share it securely with the invited employee. They can enter it at Accept invitation to create their password and link their restaurant account.</p></div><code>{invitationToken}</code><button type="button" className="button-secondary" onClick={() => void navigator.clipboard?.writeText(invitationToken)}><Copy size={15} /> Copy token</button></section>}
    <div className="workforce-section-grid">
      {canManage && <section className="panel workforce-card"><div className="panel-head compact"><div><div className="panel-kicker">TEAM SETUP</div><h2>Invite employee</h2><p>Invitations expire after seven days and can only be accepted by the matching account email.</p></div><Users size={20} /></div>
        <form className="workforce-form-grid" onSubmit={inviteEmployee}>
          <Field label="Full name"><input value={invite.full_name} onChange={(event) => setInvite({ ...invite, full_name: event.target.value })} minLength={2} maxLength={160} required /></Field>
          <Field label="Email"><input type="email" value={invite.email} onChange={(event) => setInvite({ ...invite, email: event.target.value })} required /></Field>
          <Field label="Job title"><input value={invite.job_title} onChange={(event) => setInvite({ ...invite, job_title: event.target.value })} maxLength={120} placeholder="e.g. Marketing coordinator" /></Field>
          <Field label="Role"><select value={invite.role} onChange={(event) => setInvite({ ...invite, role: event.target.value })}><option value="employee">Employee</option><option value="department_manager">Department manager</option>{context?.role === "business_owner" && <option value="restaurant_admin">Restaurant Admin</option>}</select></Field>
          <Field label="Profile information"><input value={invite.bio} onChange={(event) => setInvite({ ...invite, bio: event.target.value })} maxLength={1000} placeholder="Background, expertise or notes" /></Field>
          <Field label="Branch"><select value={invite.branch_id} onChange={(event) => setInvite({ ...invite, branch_id: event.target.value })}><option value="">All branches</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select></Field>
          <button className="button-primary" disabled={saving || !restaurantId}><Plus size={15} /> Create invitation</button>
        </form>
      </section>}
      <section className="panel workforce-card"><div className="panel-head compact"><div><div className="panel-kicker">LOCATION STRUCTURE</div><h2>Branches</h2><p>Employees and agent assignments can be limited to one branch.</p></div></div>
        {canManage && <form className="workforce-form-grid branch-create-form" onSubmit={createBranch}><Field label="Branch name"><input value={branchName} onChange={(event) => setBranchName(event.target.value)} minLength={2} maxLength={120} required /></Field><Field label="Address"><input value={branchAddress} onChange={(event) => setBranchAddress(event.target.value)} maxLength={400} /></Field><button className="button-secondary" disabled={saving || !restaurantId}><Plus size={15} /> Add branch</button></form>}
        <div className="workforce-branch-list">{branches.map((branch) => <div className="workforce-branch-row" key={branch.id}><div><b>{branch.name}</b><small>{branch.address || "No address added"}</small></div><span className={`workforce-state ${branch.status}`}>{branch.status}</span></div>)}{!branches.length && <p className="profile-muted">No branches have been added.</p>}</div>
      </section>
    </div>
    <section className="panel workforce-card"><div className="panel-head compact"><div><div className="panel-kicker">YOUR WORKSPACE</div><h2>Team members <span className="workforce-count">{employees.length}</span></h2></div></div>
      {loading ? <div className="workforce-loading"><LoaderCircle className="spin" size={18} /> Loading employees…</div> : employees.length ? <div className="workforce-employee-list">{employees.map((employee) => <article className="workforce-employee" key={employee.id}>
        <div className="workforce-employee-avatar">{employee.full_name.split(/\s+/).map((part) => part[0]).join("").slice(0, 2).toUpperCase()}</div>
        <div className="workforce-employee-main"><div className="workforce-employee-title"><b>{employee.full_name}</b><span className={`workforce-state ${employee.status}`}>{employee.status}</span></div><span>{employee.job_title || employee.role.replaceAll("_", " ")} · {employee.email}</span><small>{employee.branch_name || "All branches"} · {employee.assigned_agents.length} AI agents · {employee.assigned_tasks} tasks</small>
          <details className="workforce-details"><summary>Profile, permissions and history <ChevronDown size={14} /></summary><div className="workforce-details-body"><p><b>Permissions:</b> {employee.permissions.map((permission) => permission.replaceAll(".", " · ")).join(", ") || "None"}</p><p><b>AI agents:</b> {employee.assigned_agents.map((agent) => agent.name).join(", ") || "No agent assignments"}</p><p><b>Profile:</b> {employee.profile.bio || "No additional profile information"}</p><p><b>Account:</b> {employee.user_id ? "Linked to a RestaurantAI account" : "Invitation pending"}</p>{employee.activity_history.length > 0 && <div className="workforce-employee-history"><b>Recent employee activity</b>{employee.activity_history.map((entry, index) => <span key={`${entry.action}-${index}`}>{entry.action.replaceAll("_", " ")} · {new Date(entry.created_at).toLocaleString()}</span>)}</div>}{canManage && employee.status !== "disabled" && <div className="workforce-inline-actions"><Field label="Full name"><input key={`${employee.id}-name-${employee.full_name}`} defaultValue={employee.full_name} maxLength={160} onBlur={(event) => { if (event.target.value.trim() !== employee.full_name) void changeEmployee(employee, { full_name: event.target.value.trim() }); }} /></Field><Field label="Job title"><input key={`${employee.id}-title-${employee.job_title}`} defaultValue={employee.job_title} maxLength={120} onBlur={(event) => { if (event.target.value !== employee.job_title) void changeEmployee(employee, { job_title: event.target.value }); }} /></Field><Field label="Profile information"><input key={`${employee.id}-bio-${employee.profile.bio || ""}`} defaultValue={employee.profile.bio || ""} maxLength={1000} onBlur={(event) => { if (event.target.value !== (employee.profile.bio || "")) void changeEmployee(employee, { profile: { ...employee.profile, bio: event.target.value } }); }} /></Field><Field label="Role"><select value={employee.role} onChange={(event) => void changeEmployee(employee, { role: event.target.value })}><option value="employee">Employee</option><option value="department_manager">Department manager</option>{context?.role === "business_owner" && <><option value="restaurant_admin">Restaurant Admin</option><option value="restaurant_manager">Legacy Restaurant Manager</option></>}</select></Field><Field label="Branch"><select value={employee.branch_id || ""} onChange={(event) => void changeEmployee(employee, { branch_id: event.target.value ? Number(event.target.value) : null })}><option value="">All branches</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select></Field>{context?.role === "business_owner" && ["restaurant_admin", "restaurant_manager"].includes(employee.role) && <div className="workforce-permission-list"><b>Restaurant Admin permissions</b>{(context.permission_catalog?.[employee.role] || []).map((permission) => <label className="workforce-check" key={permission}><input type="checkbox" checked={employee.permissions.includes(permission)} disabled={saving} onChange={(event) => { const permissions = event.target.checked ? [...employee.permissions, permission] : employee.permissions.filter((item) => item !== permission); void changeEmployee(employee, { permissions }); }} /><span>{permission}</span></label>)}</div>}{employee.status === "invited" && canManage && <button className="button-secondary" type="button" disabled={saving} onClick={() => void resendInvitation(employee)}>Resend invitation</button>}<button className="button-secondary danger-action" type="button" disabled={saving} onClick={() => void disableEmployee(employee)}>Remove employee</button></div>}</div></details>
        </div>
      </article>)}</div> : <div className="workforce-empty"><Users size={23} /><b>No employees in this restaurant yet</b><span>Create an invitation to add the first employee.</span></div>}
    </section>
    <section className="panel workforce-card workforce-accept"><div className="panel-head compact"><div><div className="panel-kicker">JOIN A WORKSPACE</div><h2>Accept an invitation</h2><p>If you are already signed in with the invited email, enter the token here. New employees can use the invitation page to create a password.</p></div></div><form className="workforce-accept-form" onSubmit={acceptInvitation}><Field label="Invitation token"><input value={acceptToken} onChange={(event) => setAcceptToken(event.target.value)} minLength={32} maxLength={200} required /></Field><button className="button-secondary" disabled={saving}><Check size={15} /> Accept invitation</button></form></section>
  </div>;
}

export function AgentManagementPage({ restaurants }: { restaurants: WorkforceRestaurant[] }) {
  const [restaurantId, setRestaurantId] = useState("");
  const [branchId, setBranchId] = useState("");
  const [context, setContext] = useState<Context | null>(null);
  const [branches, setBranches] = useState<Branch[]>([]);
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [drafts, setDrafts] = useState<Record<string, AgentDraft>>({});
  const [assignments, setAssignments] = useState<Record<string, { employee_ids: number[]; primary_employee_id: number | null }>>({});
  const [saving, setSaving] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const params = useMemo(() => `?restaurant_id=${restaurantId}${branchId ? `&branch_id=${branchId}` : ""}`, [restaurantId, branchId]);

  const load = useCallback(async () => {
    if (!restaurantId) return;
    setLoading(true); setError("");
    try {
      const restaurantParams = `?restaurant_id=${restaurantId}`;
      const [nextContext, nextAgents, nextEmployees, nextBranches] = await Promise.all([
        getJson<Context>(`/workforce/context${restaurantParams}`), getJson<Agent[]>(`/workforce/agents${params}`),
        getJson<Employee[]>(`/workforce/employees${restaurantParams}`), getJson<Branch[]>(`/workforce/branches${restaurantParams}`),
      ]);
      setContext(nextContext); setAgents(nextAgents); setEmployees(nextEmployees); setBranches(nextBranches);
      setDrafts(Object.fromEntries(nextAgents.map((agent) => [agent.slug, {
        name: agent.name, description: agent.description, role: agent.role, status: agent.status,
        responsibilities_text: agent.responsibilities.join("\n"), permissions: agent.permissions,
        approval_required: agent.approval_required, approval_actions: agent.approval_actions,
      }])));
      setAssignments(Object.fromEntries(nextAgents.map((agent) => [agent.slug, {
        employee_ids: agent.assigned_employees.map((item) => item.id), primary_employee_id: agent.primary_employee_id,
      }])));
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not load AI agents."); }
    finally { setLoading(false); }
  }, [restaurantId, params]);
  useEffect(() => { if (!restaurantId && restaurants[0]) setRestaurantId(String(restaurants[0].id)); }, [restaurantId, restaurants]);
  useEffect(() => { void load(); }, [load]);

  function toggleEmployee(agent: Agent, employeeId: number) {
    setAssignments((current) => {
      const old = current[agent.slug] || { employee_ids: [], primary_employee_id: null };
      const has = old.employee_ids.includes(employeeId);
      const employee_ids = has ? old.employee_ids.filter((id) => id !== employeeId) : [...old.employee_ids, employeeId];
      return { ...current, [agent.slug]: { employee_ids, primary_employee_id: has && old.primary_employee_id === employeeId ? null : old.primary_employee_id ?? (has ? null : employeeId) } };
    });
  }

  async function saveAgent(agent: Agent) {
    setSaving(agent.slug); setError(""); setNotice("");
    try {
      if (context?.permissions.includes("agents.manage")) {
        const draft = drafts[agent.slug];
        await sendJson(`/workforce/agents/${agent.slug}${params}`, "PUT", {
          name: draft.name, description: draft.description, role: draft.role, status: draft.status,
          responsibilities: draft.responsibilities_text.split("\n").map((item) => item.trim()).filter(Boolean),
          permissions: draft.permissions, approval_required: draft.approval_required, approval_actions: draft.approval_actions,
        });
      }
      const assignment = assignments[agent.slug] || { employee_ids: [], primary_employee_id: null };
      if (context?.permissions.includes("agents.assign")) {
        await sendJson(`/workforce/agents/${agent.slug}/assignments${params}`, "PUT", assignment);
      }
      setNotice(`${agent.name} settings and employee assignments saved.`); await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not save agent settings."); }
    finally { setSaving(""); }
  }

  return <div className="workforce-page">
    <Header eyebrow="AI TEAM MANAGEMENT" title="AI Agents" subtitle="Configure restaurant-specific roles, operating status, permissions, approval gates, and employee collaboration without replacing the existing agent catalog." />
    <section className="panel workforce-toolbar"><RestaurantPicker restaurants={restaurants} value={restaurantId} onChange={(value) => { setRestaurantId(value); setBranchId(""); }} />
      <Field label="Branch"><select value={branchId} onChange={(event) => setBranchId(event.target.value)}><option value="">Restaurant-wide agents</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select></Field>
      <div className="workforce-toolbar-meta"><span className="workforce-role-chip">{agents.length} existing agent definitions</span><button className="button-secondary" type="button" onClick={() => void load()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    </section>
    {error && <div className="campaign-error" role="alert">{error}</div>}{notice && <div className="workforce-notice" role="status">{notice}</div>}
    {loading ? <div className="workforce-loading"><LoaderCircle className="spin" size={18} /> Loading AI agents…</div> : <div className="workforce-agent-grid">{agents.map((agent) => {
      const assignment = assignments[agent.slug] || { employee_ids: [], primary_employee_id: null };
      const draft = drafts[agent.slug] || { name: agent.name, description: agent.description, role: agent.role, status: agent.status, responsibilities_text: agent.responsibilities.join("\n"), permissions: agent.permissions, approval_required: agent.approval_required, approval_actions: agent.approval_actions };
      const updateDraft = (patch: Partial<AgentDraft>) => setDrafts((current) => ({ ...current, [agent.slug]: { ...draft, ...patch } }));
      return <article className="panel workforce-agent-card" key={agent.slug}>
        <div className="workforce-agent-top"><div className="workforce-agent-mark"><WandSparkles size={18} /></div><span className={`workforce-state ${draft.status}`}>{draft.status}</span></div>
        <h2>{draft.name}</h2><p>{draft.role} · {agent.execution_count} recorded executions · {agent.completed_tasks}/{agent.task_count} tasks completed</p>
        <details className="workforce-details"><summary>Agent details and responsibilities <ChevronDown size={14} /></summary><div className="workforce-details-body"><p>{agent.description}</p><ul>{agent.responsibilities.map((line, index) => <li key={index}>{line}</li>)}</ul><p><b>Agent permissions:</b> {agent.permissions.join(", ") || "No capabilities"}</p><p><b>Approval actions:</b> {agent.approval_actions.map((action) => action.replaceAll("_", " ")).join(", ") || "Configured per task"}</p></div></details>
        <div className="workforce-agent-controls">
          <Field label="Agent name"><input disabled={!context?.permissions.includes("agents.manage")} value={draft.name} maxLength={120} onChange={(event) => updateDraft({ name: event.target.value })} /></Field>
          <Field label="Role"><input disabled={!context?.permissions.includes("agents.manage")} value={draft.role} maxLength={120} onChange={(event) => updateDraft({ role: event.target.value })} /></Field>
          <Field label="Description"><textarea disabled={!context?.permissions.includes("agents.manage")} value={draft.description} maxLength={4000} rows={3} onChange={(event) => updateDraft({ description: event.target.value })} /></Field>
          <Field label="Responsibilities (one per line)"><textarea disabled={!context?.permissions.includes("agents.manage")} value={draft.responsibilities_text} maxLength={8000} rows={4} onChange={(event) => updateDraft({ responsibilities_text: event.target.value })} /></Field>
          <Field label="Agent status"><select disabled={!context?.permissions.includes("agents.manage")} value={draft.status} onChange={(event) => updateDraft({ status: event.target.value as Agent["status"] })}><option value="active">Active</option><option value="paused">Paused</option><option value="disabled">Disabled</option></select></Field>
          <div className="workforce-permission-list"><b>Capabilities</b>{["task.execute", "task.create", "task.comment"].map((permission) => <label className="workforce-check" key={permission}><input disabled={!context?.permissions.includes("agents.manage")} type="checkbox" checked={draft.permissions.includes(permission)} onChange={(event) => updateDraft({ permissions: event.target.checked ? [...draft.permissions, permission] : draft.permissions.filter((item) => item !== permission) })} /><span>{permission}</span></label>)}</div>
          <label className="workforce-check"><input disabled={!context?.permissions.includes("agents.manage")} type="checkbox" checked={draft.approval_required} onChange={(event) => updateDraft({ approval_required: event.target.checked })} /><span>Require human review for agent task output</span></label>
          <div className="workforce-permission-list"><b>Protected actions requiring approval</b>{["publish_social_post", "launch_campaign", "send_customer_communication", "operational_change"].map((action) => <label className="workforce-check" key={action}><input disabled={!context?.permissions.includes("agents.manage")} type="checkbox" checked={draft.approval_actions.includes(action)} onChange={(event) => updateDraft({ approval_actions: event.target.checked ? [...draft.approval_actions, action] : draft.approval_actions.filter((item) => item !== action) })} /><span>{action.replaceAll("_", " ")}</span></label>)}</div>
        </div>
        <div className="workforce-assignees"><div className="workforce-subheading"><b>Assign employees</b><small>{assignment.employee_ids.length} assigned</small></div>
          {employees.filter((employee) => employee.status === "active").map((employee) => <div className="workforce-assignee-row" key={employee.id}>
            <label><input disabled={!context?.permissions.includes("agents.assign")} type="checkbox" checked={assignment.employee_ids.includes(employee.id)} onChange={() => toggleEmployee(agent, employee.id)} /><span>{employee.full_name}<small>{employee.job_title || employee.role.replaceAll("_", " ")}</small></span></label>
            {assignment.employee_ids.includes(employee.id) && <label className="workforce-primary"><input disabled={!context?.permissions.includes("agents.assign")} type="radio" name={`primary-${agent.slug}`} checked={assignment.primary_employee_id === employee.id} onChange={() => setAssignments({ ...assignments, [agent.slug]: { ...assignment, primary_employee_id: employee.id } })} /> Primary</label>}
          </div>)}
          {!employees.some((employee) => employee.status === "active") && <p className="profile-muted">Invite and activate an employee before assigning this agent.</p>}
        </div>
        <button type="button" className="button-primary workforce-save" disabled={saving === agent.slug || !(context?.permissions.includes("agents.manage") || context?.permissions.includes("agents.assign"))} onClick={() => void saveAgent(agent)}>{saving === agent.slug ? <LoaderCircle className="spin" size={15} /> : <Check size={15} />} Save agent and assignments</button>
      </article>;
    })}</div>}
  </div>;
}

export function WorkforceTasksPage({ restaurants }: { restaurants: WorkforceRestaurant[] }) {
  const [restaurantId, setRestaurantId] = useState("");
  const [context, setContext] = useState<Context | null>(null);
  const [branches, setBranches] = useState<Branch[]>([]);
  const [employees, setEmployees] = useState<Employee[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [activity, setActivity] = useState<ActivityItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [commentDrafts, setCommentDrafts] = useState<Record<number, string>>({});
  const [form, setForm] = useState({ branch_id: "", agent_slug: "", employee_id: "", title: "", description: "", action_type: "work", priority: "normal", due_at: "" });
  const can = (permission: string) => context?.permissions.includes(permission) ?? false;

  const load = useCallback(async () => {
    if (!restaurantId) return;
    setLoading(true); setError(""); setContext(null); setBranches([]); setEmployees([]); setAgents([]); setTasks([]); setActivity([]);
    try {
      const params = `?restaurant_id=${restaurantId}`;
      const nextContext = await getJson<Context>(`/workforce/context${params}`);
      const hasPermission = (permission: string) => nextContext.permissions.includes(permission);
      const [nextBranches, nextEmployees, nextAgents, nextTasks, nextActivity] = await Promise.all([
        hasPermission("branches.view") ? getJson<Branch[]>(`/workforce/branches${params}`) : Promise.resolve([] as Branch[]),
        hasPermission("employees.view") ? getJson<Employee[]>(`/workforce/employees${params}`) : Promise.resolve([] as Employee[]),
        hasPermission("agents.view") ? getJson<Agent[]>(`/workforce/agents${params}`) : Promise.resolve([] as Agent[]),
        hasPermission("tasks.view") ? getJson<Task[]>(`/workforce/tasks${params}`) : Promise.resolve([] as Task[]),
        hasPermission("activity.view")
          ? getJson<ActivityItem[]>(`/workforce/activity${params}&limit=30`)
          : Promise.resolve([] as ActivityItem[]),
      ]);
      setContext(nextContext); setBranches(nextBranches); setEmployees(nextEmployees); setAgents(nextAgents); setTasks(nextTasks); setActivity(nextActivity);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not load tasks."); }
    finally { setLoading(false); }
  }, [restaurantId]);
  useEffect(() => { if (!restaurantId && restaurants[0]) setRestaurantId(String(restaurants[0].id)); }, [restaurantId, restaurants]);
  useEffect(() => { void load(); }, [load]);

  async function createTask(event: React.FormEvent) {
    event.preventDefault(); setSaving(true); setError(""); setNotice("");
    try {
      await sendJson<Task>("/workforce/tasks", "POST", {
        restaurant_id: Number(restaurantId), branch_id: form.branch_id ? Number(form.branch_id) : null,
        agent_slug: form.agent_slug || null, employee_id: form.employee_id ? Number(form.employee_id) : null,
        title: form.title, description: form.description, action_type: form.action_type,
        priority: form.priority, due_at: form.due_at ? new Date(form.due_at).toISOString() : null,
      });
      setForm({ ...form, title: "", description: "", due_at: "" }); setNotice("Task created. Any configured approval requirement is enforced by the backend."); await load();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Could not create task."); }
    finally { setSaving(false); }
  }

  async function taskAction(task: Task, action: "run-agent" | "approval", data?: unknown) {
    setSaving(true); setError(""); setNotice("");
    try { await sendJson(`/workforce/tasks/${task.id}/${action}`, "POST", data); setNotice(action === "approval" ? "Human decision recorded." : "Agent execution recorded for this task."); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Task action failed."); }
    finally { setSaving(false); }
  }

  async function updateTask(task: Task, body: Record<string, unknown>) {
    setSaving(true); setError(""); setNotice("");
    try { await sendJson(`/workforce/tasks/${task.id}`, "PATCH", body); setNotice("Task updated."); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Could not update task."); }
    finally { setSaving(false); }
  }

  async function addComment(task: Task) {
    const body = commentDrafts[task.id]?.trim(); if (!body) return;
    setSaving(true); setError("");
    try { await sendJson(`/workforce/tasks/${task.id}/comments`, "POST", { body }); setCommentDrafts({ ...commentDrafts, [task.id]: "" }); await load(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Could not add comment."); }
    finally { setSaving(false); }
  }

  const activeAgents = agents.filter((agent) => agent.status === "active");
  const activeEmployees = employees.filter((employee) => employee.status === "active");

  return <div className="workforce-page">
    <Header eyebrow="COLLABORATIVE WORK" title="Tasks & approvals" subtitle="Create work for existing AI agents and employees, track comments and activity, and require human decisions before protected actions or configured agent output can complete." />
    <section className="panel workforce-toolbar"><RestaurantPicker restaurants={restaurants} value={restaurantId} onChange={setRestaurantId} /><div className="workforce-toolbar-meta"><span className="workforce-role-chip">{context?.role?.replaceAll("_", " ") || "Loading access"}</span><button className="button-secondary" type="button" onClick={() => void load()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div></section>
    {error && <div className="campaign-error" role="alert">{error}</div>}{notice && <div className="workforce-notice" role="status">{notice}</div>}
    {can("tasks.create") && <section className="panel workforce-card"><div className="panel-head compact"><div><div className="panel-kicker">ASSIGN WORK</div><h2>Create a task</h2><p>Tasks are restaurant-scoped. Protected actions and configured AI work automatically enter human review.</p></div><ClipboardList size={20} /></div>
      <form className="workforce-form-grid task-create-form" onSubmit={createTask}>
        <Field label="Task title"><input value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} minLength={2} maxLength={200} required /></Field>
        <Field label="Priority"><select value={form.priority} onChange={(event) => setForm({ ...form, priority: event.target.value })}><option value="low">Low</option><option value="normal">Normal</option><option value="high">High</option><option value="urgent">Urgent</option></select></Field>
        <Field label="Branch"><select value={form.branch_id} onChange={(event) => setForm({ ...form, branch_id: event.target.value })}><option value="">Restaurant-wide</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select></Field>
        <Field label="AI agent"><select value={form.agent_slug} onChange={(event) => setForm({ ...form, agent_slug: event.target.value })}><option value="">No agent</option>{activeAgents.map((agent) => <option value={agent.slug} key={agent.slug}>{agent.name}{agent.approval_required ? " · human review" : ""}</option>)}</select></Field>
        <Field label="Employee"><select value={form.employee_id} onChange={(event) => setForm({ ...form, employee_id: event.target.value })}><option value="">Unassigned</option>{activeEmployees.map((employee) => <option key={employee.id} value={employee.id}>{employee.full_name}</option>)}</select></Field>
        <Field label="Due date"><input type="datetime-local" value={form.due_at} onChange={(event) => setForm({ ...form, due_at: event.target.value })} /></Field>
        <Field label="Action type"><select value={form.action_type} onChange={(event) => setForm({ ...form, action_type: event.target.value })}><option value="work">Standard work</option><option value="publish_social_post">Publish social post · approval required</option><option value="launch_campaign">Launch campaign · approval required</option><option value="send_customer_communication">Send customer communication · approval required</option><option value="operational_change">Significant operational change · approval required</option></select></Field>
        <Field label="Description"><textarea className="workforce-wide" rows={3} value={form.description} onChange={(event) => setForm({ ...form, description: event.target.value })} maxLength={10000} /></Field>
        <button className="button-primary" disabled={saving || !restaurantId}><Plus size={15} /> Create task</button>
      </form>
    </section>}
    <div className="workforce-task-layout">
      <section className="panel workforce-card"><div className="panel-head compact"><div><div className="panel-kicker">TASK BOARD</div><h2>Tasks <span className="workforce-count">{tasks.length}</span></h2></div></div>
        {loading ? <div className="workforce-loading"><LoaderCircle className="spin" size={18} /> Loading tasks…</div> : tasks.length ? <div className="workforce-task-list">{tasks.map((task) => <article className="workforce-task" key={task.id}>
          <div className="workforce-task-heading"><div><span className="workforce-task-meta">{task.action_type.replaceAll("_", " ")} · {task.priority}</span><h3>{task.title}</h3></div><span className={`workforce-state ${task.status}`}>{task.status.replaceAll("_", " ")}</span></div>
          {task.description && <p className="workforce-task-description">{task.description}</p>}
          <div className="workforce-task-assignment"><span><WandSparkles size={14} /> {task.agent_slug?.replaceAll("-", " ") || "No AI agent"}</span><span><Users size={14} /> {task.employee_name || "Unassigned"}</span><span>{task.due_at ? `Due ${new Date(task.due_at).toLocaleString()}` : "No due date"}</span>{task.requires_approval && <strong>Human review required</strong>}</div>
          <div className="workforce-task-actions">
            {can("tasks.run_agent") && task.agent_id && ["pending", "in_progress"].includes(task.status) && <button className="button-secondary" type="button" disabled={saving} onClick={() => void taskAction(task, "run-agent")}><WandSparkles size={14} /> Run assigned agent</button>}
            {can("tasks.update") && ["pending", "rejected"].includes(task.status) && <button className="button-secondary" type="button" disabled={saving} onClick={() => void updateTask(task, { status: "in_progress" })}>Start task</button>}
            {can("tasks.update") && task.status === "in_progress" && task.requires_approval && <button className="button-secondary" type="button" disabled={saving} onClick={() => void updateTask(task, { status: "in_review" })}>Submit for review</button>}
            {can("tasks.update") && task.status === "in_progress" && !task.requires_approval && <button className="button-primary" type="button" disabled={saving} onClick={() => void updateTask(task, { status: "completed" })}><Check size={14} /> Complete task</button>}
            {can("tasks.review") && task.status === "in_review" && <><button className="button-primary" type="button" disabled={saving} onClick={() => void taskAction(task, "approval", { decision: "approved", notes: "" })}><Check size={14} /> Approve</button><button className="button-secondary" type="button" disabled={saving} onClick={() => { const notes = window.prompt("What should be changed?") || ""; if (notes) void taskAction(task, "approval", { decision: "changes_requested", notes }); }}>Request changes</button><button className="button-secondary danger-action" type="button" disabled={saving} onClick={() => { const notes = window.prompt("Reason for rejection") || ""; if (notes) void taskAction(task, "approval", { decision: "rejected", notes }); }}>Reject</button></>}
            {can("tasks.assign") && task.status !== "completed" && <details className="workforce-reassign"><summary>Reassign</summary><div className="workforce-reassign-controls"><select aria-label="Reassign agent" defaultValue={task.agent_slug || ""} onChange={(event) => void updateTask(task, { agent_slug: event.target.value || null })}><option value="">No agent</option>{activeAgents.map((agent) => <option key={agent.slug} value={agent.slug}>{agent.name}</option>)}</select><select aria-label="Reassign employee" defaultValue={task.employee_id || ""} onChange={(event) => void updateTask(task, { employee_id: event.target.value ? Number(event.target.value) : null })}><option value="">Unassigned</option>{activeEmployees.map((employee) => <option key={employee.id} value={employee.id}>{employee.full_name}</option>)}</select></div></details>}
          </div>
          <details className="workforce-details workforce-task-details" onToggle={(event) => { if ((event.currentTarget as HTMLDetailsElement).open) void getJson<Task>(`/workforce/tasks/${task.id}`).then((full) => setTasks((current) => current.map((item) => item.id === task.id ? { ...item, comments: full.comments, approvals: full.approvals } : item))).catch((reason) => setError(reason.message)); }}>
            <summary>Comments, approvals and task history <ChevronDown size={14} /></summary>
            <div className="workforce-details-body">{task.comments?.map((comment) => <div className="workforce-comment" key={comment.id}><span>{comment.author_agent_id ? "AI agent" : comment.author_employee_id ? "Employee" : "Workspace member"}</span><p>{comment.body}</p><small>{new Date(comment.created_at).toLocaleString()}</small></div>)}{task.approvals?.map((approval) => <div className="workforce-approval-row" key={approval.id}><b>{approval.decision.replaceAll("_", " ")}</b><span>{approval.notes || "No review notes"}</span><small>{new Date(approval.created_at).toLocaleString()}</small></div>)}
              {can("tasks.comment") && <form className="workforce-comment-form" onSubmit={(event) => { event.preventDefault(); void addComment(task); }}><textarea rows={2} maxLength={10000} value={commentDrafts[task.id] || ""} onChange={(event) => setCommentDrafts({ ...commentDrafts, [task.id]: event.target.value })} placeholder="Add a task comment" required /><button className="button-secondary" disabled={saving}>Add comment</button></form>}
            </div>
          </details>
        </article>)}</div> : <div className="workforce-empty"><ClipboardList size={23} /><b>No tasks yet</b><span>Create a task to coordinate employee and AI work.</span></div>}
      </section>
      <aside hidden={!can("activity.view")} className="panel workforce-card workforce-activity"><div className="panel-head compact"><div><div className="panel-kicker">AUDIT TRAIL</div><h2>Recent activity</h2></div><Activity size={19} /></div>
        {activity.length ? activity.map((item) => <div className="workforce-activity-row" key={item.id}><i /><div><b>{item.action.replaceAll("_", " ")}</b><span>{item.entity_type} #{item.entity_id}</span><small>{new Date(item.created_at).toLocaleString()}</small></div></div>) : <p className="profile-muted">No workforce activity has been recorded.</p>}
      </aside>
    </div>
  </div>;
}
