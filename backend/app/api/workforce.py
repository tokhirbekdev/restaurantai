"""Restaurant-scoped workforce, AI-agent assignment, task, and approval APIs."""
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import and_, or_, select, update, delete, func
from sqlalchemy.orm import Session

from app.agents.product_agents import PRODUCT_AGENTS
from app.auth import clear_expired_sessions, get_current_user, get_optional_current_user, hash_password, issue_session, verify_password
from app.database import get_db
from app.emailer import send_employee_invitation_email
from app.models.restaurant import AgentExecution, Restaurant
from app.models.user import User
from app.models.workforce import (
    AgentEmployeeAssignment, Branch, EmployeeMembership, RestaurantAgent,
    TaskApproval, TaskComment, WorkforceActivity, WorkforceTask,
)
from app.schemas.workforce import (
    AgentAssignmentsUpdate, AgentSettingsUpdate, BranchCreate, BranchUpdate,
    EmployeeInvite, EmployeeUpdate, InvitationAccept, TaskCommentCreate,
    TaskCreate, TaskDecision, TaskUpdate,
)
from app.security import auth_rate_limiter

router = APIRouter(prefix="/workforce", tags=["workforce"])

ROLE_PERMISSIONS = {
    "restaurant_admin": {
        "restaurants.view", "restaurants.manage", "branches.view", "branches.manage", "employees.view", "employees.manage",
        "agents.view", "agents.manage", "agents.assign", "tasks.view", "tasks.create",
        "agents.execute", "tasks.assign", "tasks.update", "tasks.review", "tasks.comment", "tasks.run_agent",
        "activity.view", "menus.view", "menus.manage", "campaigns.view", "campaigns.create", "campaigns.manage",
        "campaigns.approve", "social.view", "social.manage", "social.publish", "operations.view", "operations.manage",
        "reports.view", "ai.execute",
    },
    "restaurant_manager": {
        "restaurants.view", "restaurants.manage", "branches.view", "branches.manage", "employees.view", "employees.manage",
        "agents.view", "agents.manage", "agents.assign", "tasks.view", "tasks.create",
        "agents.execute", "tasks.assign", "tasks.update", "tasks.review", "tasks.comment", "tasks.run_agent",
        "activity.view", "menus.view", "menus.manage", "campaigns.view", "campaigns.create", "campaigns.manage",
        "campaigns.approve", "social.view", "social.manage", "social.publish", "operations.view", "operations.manage",
        "reports.view", "ai.execute",
    },
    "department_manager": {
        "branches.view", "employees.view", "agents.view", "agents.assign", "tasks.view",
        "agents.execute", "tasks.create", "tasks.assign", "tasks.update", "tasks.review", "tasks.comment",
        "tasks.run_agent", "activity.view",
    },
    "employee": {"branches.view", "tasks.view", "tasks.update", "tasks.comment"},
}
ALL_PERMISSIONS = set().union(*ROLE_PERMISSIONS.values())
AGENT_PERMISSIONS = {"task.execute", "task.create", "task.comment"}
BRANCH_WIDE_PERMISSIONS = {
    "restaurants.view", "restaurants.manage", "menus.view", "menus.manage", "campaigns.view", "campaigns.create",
    "campaigns.manage", "campaigns.approve", "social.view", "social.manage", "social.publish",
    "operations.view", "operations.manage", "reports.view", "ai.execute", "agents.execute",
}
PROTECTED_ACTIONS = {
    "publish_social_post", "launch_campaign", "send_customer_communication", "operational_change",
}
ALLOWED_ACTIONS = PROTECTED_ACTIONS | {"work"}


def _http(status_code: int, message: str):
    raise HTTPException(status_code=status_code, detail=message)


def _membership_permissions(membership: EmployeeMembership) -> set[str]:
    if membership.permissions is not None:
        return set(membership.permissions)
    return set(ROLE_PERMISSIONS.get(membership.role, set()))


def restaurant_scope(db: Session, restaurant_id: int, user: User, permission: str | None = None):
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id))
    if restaurant is None:
        _http(404, "Restaurant not found")
    if user.platform_role == "super_admin":
        return restaurant, None
    if restaurant.owner_user_id == user.id:
        return restaurant, None
    membership = db.scalar(select(EmployeeMembership).where(
        EmployeeMembership.restaurant_id == restaurant_id,
        EmployeeMembership.user_id == user.id,
        EmployeeMembership.status == "active",
    ))
    if membership is None:
        _http(404, "Restaurant not found")
    permissions = _membership_permissions(membership)
    if permission and permission not in permissions:
        _http(403, "You do not have permission to perform this action")
    if membership.branch_id is not None and permission in BRANCH_WIDE_PERMISSIONS:
        _http(403, "This permission is not available for branch-limited memberships")
    return restaurant, membership


def accessible_restaurant_ids(db: Session, user: User, permission: str | None = None) -> list[int]:
    if user.platform_role == "super_admin":
        return list(db.scalars(select(Restaurant.id)).all())
    ids = set(db.scalars(select(Restaurant.id).where(Restaurant.owner_user_id == user.id)).all())
    memberships = db.scalars(select(EmployeeMembership).where(
        EmployeeMembership.user_id == user.id, EmployeeMembership.status == "active",
    )).all()
    for membership in memberships:
        grants = _membership_permissions(membership)
        if ((permission is None or permission in grants)
                and not (membership.branch_id is not None and permission in BRANCH_WIDE_PERMISSIONS)):
            ids.add(membership.restaurant_id)
    return sorted(ids)


def _check_branch(db: Session, restaurant_id: int, branch_id: int | None, membership: EmployeeMembership | None):
    if branch_id is not None:
        branch = db.scalar(select(Branch).where(Branch.id == branch_id, Branch.restaurant_id == restaurant_id))
        if branch is None or branch.status != "active":
            _http(404, "Branch not found")
    if membership and membership.branch_id is not None and branch_id not in {None, membership.branch_id}:
        _http(404, "Branch not found")
    if membership and membership.branch_id is not None and branch_id is None:
        return membership.branch_id
    return branch_id


def _employee(db: Session, restaurant_id: int, employee_id: int | None, branch_id: int | None = None):
    if employee_id is None:
        return None
    employee = db.scalar(select(EmployeeMembership).where(
        EmployeeMembership.id == employee_id,
        EmployeeMembership.restaurant_id == restaurant_id,
        EmployeeMembership.status == "active",
    ))
    if employee is None:
        _http(404, "Employee not found")
    if branch_id is not None and employee.branch_id not in {None, branch_id}:
        _http(422, "Employee is assigned to a different branch")
    return employee


def _agent_definition(slug: str):
    definition = PRODUCT_AGENTS.get(slug)
    if definition is None:
        _http(404, "AI agent not found")
    return definition


def _agent_profile(db: Session, restaurant_id: int, slug: str, branch_id: int | None = None, *, create: bool = False):
    definition = _agent_definition(slug)
    row = db.scalar(select(RestaurantAgent).where(
        RestaurantAgent.restaurant_id == restaurant_id,
        RestaurantAgent.slug == slug,
        RestaurantAgent.branch_id == branch_id,
    ))
    if row is None and create:
        row = RestaurantAgent(
            restaurant_id=restaurant_id, branch_id=branch_id, slug=slug,
            name=definition["name"], description=definition["instructions"],
            role=definition["name"], responsibilities=[definition["instructions"]],
            status="active", permissions=["task.execute", "task.create", "task.comment"],
            approval_required=True, approval_actions=sorted(PROTECTED_ACTIONS),
        )
        db.add(row)
        db.flush()
    return row


def _record(db: Session, restaurant_id: int, entity_type: str, entity_id: int, action: str,
            user: User | None = None, membership: EmployeeMembership | None = None,
            agent: RestaurantAgent | None = None, branch_id: int | None = None, details=None):
    db.add(WorkforceActivity(
        restaurant_id=restaurant_id, branch_id=branch_id,
        actor_user_id=user.id if user else None,
        actor_employee_id=membership.id if membership else None,
        actor_agent_id=agent.id if agent else None,
        entity_type=entity_type, entity_id=entity_id, action=action, details=details or {},
    ))


def _employee_payload(db: Session, item: EmployeeMembership):
    branch = db.get(Branch, item.branch_id) if item.branch_id else None
    assigned_agents = db.scalars(
        select(RestaurantAgent).join(AgentEmployeeAssignment).where(AgentEmployeeAssignment.employee_id == item.id)
    ).all()
    task_count = db.scalar(select(func.count()).select_from(WorkforceTask).where(WorkforceTask.employee_id == item.id)) or 0
    history = db.scalars(select(WorkforceActivity).where(
        or_(WorkforceActivity.actor_employee_id == item.id,
            and_(WorkforceActivity.entity_type == "employee", WorkforceActivity.entity_id == item.id))
    ).order_by(WorkforceActivity.created_at.desc()).limit(20)).all()
    return {
        "id": item.id, "restaurant_id": item.restaurant_id, "branch_id": item.branch_id,
        "branch_name": branch.name if branch else None, "user_id": item.user_id,
        "full_name": item.full_name, "email": item.email, "job_title": item.job_title,
        "profile": item.profile or {}, "role": item.role,
        "permissions": item.permissions if item.permissions is not None else sorted(ROLE_PERMISSIONS.get(item.role, set())),
        "status": item.status, "assigned_agents": [{"id": x.id, "slug": x.slug, "name": x.name} for x in assigned_agents],
        "assigned_tasks": task_count, "created_at": item.created_at, "updated_at": item.updated_at,
        "invite_expires_at": item.invite_expires_at,
        "activity_history": [{"action": x.action, "entity_type": x.entity_type,
            "created_at": x.created_at, "details": x.details or {}} for x in history],
    }


def _task_payload(db: Session, task: WorkforceTask, detailed: bool = False):
    result = {
        "id": task.id, "restaurant_id": task.restaurant_id, "branch_id": task.branch_id,
        "agent_id": task.agent_id, "employee_id": task.employee_id,
        "agent_slug": db.get(RestaurantAgent, task.agent_id).slug if task.agent_id and db.get(RestaurantAgent, task.agent_id) else None,
        "employee_name": db.get(EmployeeMembership, task.employee_id).full_name if task.employee_id and db.get(EmployeeMembership, task.employee_id) else None,
        "created_by_user_id": task.created_by_user_id, "title": task.title,
        "description": task.description, "action_type": task.action_type,
        "priority": task.priority, "status": task.status, "due_at": task.due_at,
        "requires_approval": task.requires_approval, "created_at": task.created_at,
        "completed_at": task.completed_at, "updated_at": task.updated_at,
    }
    if detailed:
        comments = db.scalars(select(TaskComment).where(TaskComment.task_id == task.id).order_by(TaskComment.id.asc())).all()
        decisions = db.scalars(select(TaskApproval).where(TaskApproval.task_id == task.id).order_by(TaskApproval.id.asc())).all()
        result["comments"] = [{"id": x.id, "body": x.body, "author_user_id": x.author_user_id,
            "author_employee_id": x.author_employee_id, "author_agent_id": x.author_agent_id, "created_at": x.created_at} for x in comments]
        result["approvals"] = [{"id": x.id, "decision": x.decision, "reviewer_user_id": x.reviewer_user_id,
            "notes": x.notes, "created_at": x.created_at} for x in decisions]
    return result


@router.get("/branches")
def list_branches(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "branches.view")
    query = select(Branch).where(Branch.restaurant_id == restaurant.id)
    if membership and membership.branch_id is not None:
        query = query.where(Branch.id == membership.branch_id)
    return db.scalars(query.order_by(Branch.name)).all()


@router.get("/context")
def workforce_context(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, restaurant_id, user)
    return {"restaurant_id": restaurant.id, "role": "business_owner" if membership is None else membership.role,
        "employee_id": membership.id if membership else None,
        "branch_id": membership.branch_id if membership else None,
        "permissions": sorted(ALL_PERMISSIONS if membership is None else _membership_permissions(membership)),
        "permission_catalog": ({role: sorted(perms) for role, perms in ROLE_PERMISSIONS.items()} if membership is None else {})}


@router.post("/branches", status_code=status.HTTP_201_CREATED)
def create_branch(restaurant_id: int, payload: BranchCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "branches.manage")
    row = Branch(restaurant_id=restaurant.id, name=payload.name.strip(), address=payload.address.strip())
    db.add(row)
    try:
        db.flush()
    except Exception:
        db.rollback()
        _http(409, "A branch with this name already exists")
    _record(db, restaurant.id, "branch", row.id, "created", user, membership)
    db.commit(); db.refresh(row)
    return row


@router.patch("/branches/{branch_id}")
def update_branch(branch_id: int, payload: BranchUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(Branch).where(Branch.id == branch_id))
    if row is None:
        _http(404, "Branch not found")
    _, membership = restaurant_scope(db, row.restaurant_id, user, "branches.manage")
    if membership and membership.branch_id is not None and membership.branch_id != row.id:
        _http(404, "Branch not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, key, value.strip() if isinstance(value, str) else value)
    _record(db, row.restaurant_id, "branch", row.id, "updated", user, membership)
    db.commit(); db.refresh(row)
    return row


@router.get("/employees")
def list_employees(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "employees.view")
    rows = db.scalars(select(EmployeeMembership).where(EmployeeMembership.restaurant_id == restaurant.id).order_by(EmployeeMembership.full_name)).all()
    if membership and membership.role == "employee":
        rows = [row for row in rows if row.id == membership.id]
    elif membership and membership.branch_id is not None:
        rows = [row for row in rows if row.branch_id in {None, membership.branch_id}]
    return [_employee_payload(db, row) for row in rows]


@router.post("/employees", status_code=status.HTTP_201_CREATED)
def invite_employee(restaurant_id: int, payload: EmployeeInvite, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "employees.manage")
    if membership and payload.role in {"restaurant_manager", "restaurant_admin"}:
        _http(403, "Only the restaurant owner can invite a Restaurant Admin")
    branch_id = _check_branch(db, restaurant.id, payload.branch_id, membership)
    role_permissions = ROLE_PERMISSIONS[payload.role]
    requested = set(payload.permissions) if payload.permissions is not None else role_permissions
    if not requested.issubset(role_permissions):
        _http(422, "Permissions exceed the selected employee role")
    if membership and not requested.issubset(_membership_permissions(membership)):
        _http(403, "You cannot grant permissions you do not have")
    email = payload.email.strip().lower()
    duplicate = db.scalar(select(EmployeeMembership).where(EmployeeMembership.restaurant_id == restaurant.id,
                                                           EmployeeMembership.email == email))
    if duplicate:
        _http(409, "An employee record already exists for this restaurant and email")
    invitation_token = secrets.token_urlsafe(36)
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    row = EmployeeMembership(
        restaurant_id=restaurant.id, branch_id=branch_id, full_name=payload.full_name.strip(),
        email=email, job_title=payload.job_title.strip(), profile=payload.profile,
        role=payload.role, permissions=sorted(requested), status="invited",
        invite_token_hash=hashlib.sha256(invitation_token.encode("ascii")).hexdigest(), invite_expires_at=expires,
    )
    db.add(row); db.flush()
    _record(db, restaurant.id, "employee", row.id, "invited", user, membership, branch_id=branch_id,
            details={"email": email, "role": payload.role})
    db.commit(); db.refresh(row)
    email_sent = send_employee_invitation_email(row.email, row.full_name, restaurant.name, invitation_token, expires.isoformat())
    result = _employee_payload(db, row)
    result["invitation_token"] = invitation_token
    result["invitation_expires_at"] = expires
    result["invitation_email_sent"] = email_sent
    return result


@router.post("/employees/{employee_id}/resend-invitation")
def resend_invitation(employee_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(EmployeeMembership).where(EmployeeMembership.id == employee_id))
    if row is None:
        _http(404, "Employee not found")
    restaurant, actor = restaurant_scope(db, row.restaurant_id, user, "employees.manage")
    if actor and actor.branch_id is not None and row.branch_id != actor.branch_id:
        _http(404, "Employee not found")
    if row.status != "invited" or row.user_id is not None:
        _http(409, "Only pending invitations can be resent")
    token = secrets.token_urlsafe(36)
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    row.invite_token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    row.invite_expires_at = expires
    _record(db, row.restaurant_id, "employee", row.id, "invitation_resent", user, actor,
            branch_id=row.branch_id)
    db.commit(); db.refresh(row)
    email_sent = send_employee_invitation_email(row.email, row.full_name, restaurant.name, token, expires.isoformat())
    result = _employee_payload(db, row)
    result["invitation_token"] = token
    result["invitation_expires_at"] = expires
    result["invitation_email_sent"] = email_sent
    return result


@router.post("/invitations/accept")
def accept_invitation(payload: InvitationAccept, request: Request, response: Response, db: Session = Depends(get_db), user: User | None = Depends(get_optional_current_user)):
    token_hash = hashlib.sha256(payload.token.encode("ascii")).hexdigest()
    auth_rate_limiter.check("invitation_accept", request, token_hash)
    row = db.scalar(select(EmployeeMembership).where(EmployeeMembership.invite_token_hash == token_hash))
    expires_at = row.invite_expires_at if row else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if row is None or row.status != "invited" or not expires_at or expires_at <= datetime.now(timezone.utc):
        _http(400, "Invitation is invalid or expired")
    if user is not None and row.email.casefold() != user.email.casefold():
        if not payload.password:
            _http(403, "Invitation email does not match the signed-in account. Enter the invited account password to switch accounts")
        user = None
    if user is not None:
        if row.user_id is not None and row.user_id != user.id:
            _http(409, "This invitation is already linked to another account")
    else:
        user = db.scalar(select(User).where(User.email == row.email.casefold()))
        if user is not None:
            if not payload.password or not verify_password(payload.password, user.password_hash):
                _http(401, "Enter the existing account password to accept this invitation")
        else:
            if not payload.password:
                _http(400, "A password is required to create your employee account")
            user = User(email=row.email.casefold(), password_hash=hash_password(payload.password))
            db.add(user)
            try:
                db.flush()
            except Exception:
                db.rollback()
                _http(409, "An account with this email was created concurrently. Sign in and accept the invitation again")
        if row.user_id is not None and row.user_id != user.id:
            _http(409, "This invitation is already linked to another account")
    row.user_id = user.id
    row.status = "active"
    user.email_verified = True
    row.invite_token_hash = None
    row.invite_expires_at = None
    _record(db, row.restaurant_id, "employee", row.id, "accepted_invitation", user, row,
            branch_id=row.branch_id)
    db.commit(); db.refresh(row)
    clear_expired_sessions(db, force=True)
    issue_session(user, db, response)
    return _employee_payload(db, row)


@router.patch("/employees/{employee_id}")
def update_employee(employee_id: int, payload: EmployeeUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(EmployeeMembership).where(EmployeeMembership.id == employee_id))
    if row is None:
        _http(404, "Employee not found")
    _, actor = restaurant_scope(db, row.restaurant_id, user, "employees.manage")
    if actor and actor.branch_id is not None and row.branch_id != actor.branch_id:
        _http(404, "Employee not found")
    values = payload.model_dump(exclude_unset=True)
    if actor and values.get("role") in {"restaurant_manager", "restaurant_admin"}:
        _http(403, "Only the restaurant owner can assign the Restaurant Admin role")
    if "branch_id" in values:
        values["branch_id"] = _check_branch(db, row.restaurant_id, values["branch_id"], actor)
    role = values.get("role", row.role)
    if role not in ROLE_PERMISSIONS:
        _http(422, "Unknown membership role")
    if "permissions" in values:
        requested = set(values["permissions"] or [])
        if not requested.issubset(ROLE_PERMISSIONS[role]):
            _http(422, "Permissions exceed the selected employee role")
        values["permissions"] = sorted(requested)
    elif "role" in values:
        values["permissions"] = sorted(ROLE_PERMISSIONS[role])
    if actor and ("permissions" in values or "role" in values):
        actor_permissions = _membership_permissions(actor)
        target_permissions = set(values.get("permissions", row.permissions if row.permissions is not None else ROLE_PERMISSIONS[role]))
        if not target_permissions.issubset(actor_permissions):
            _http(403, "You cannot grant permissions you do not have")
    if row.status == "invited" and values.get("status") == "active" and row.user_id is None:
        _http(409, "An invited employee must accept their invitation before activation")
    for key, value in values.items():
        if value is not None:
            setattr(row, key, value.strip() if isinstance(value, str) else value)
    _record(db, row.restaurant_id, "employee", row.id, "updated", user, actor,
            branch_id=row.branch_id, details={"fields": sorted(values)})
    db.commit(); db.refresh(row)
    return _employee_payload(db, row)


@router.delete("/employees/{employee_id}", status_code=status.HTTP_204_NO_CONTENT)
def disable_employee(employee_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(EmployeeMembership).where(EmployeeMembership.id == employee_id))
    if row is None:
        _http(404, "Employee not found")
    _, actor = restaurant_scope(db, row.restaurant_id, user, "employees.manage")
    if actor and actor.branch_id is not None and row.branch_id != actor.branch_id:
        _http(404, "Employee not found")
    row.status = "disabled"
    row.invite_token_hash = None
    row.invite_expires_at = None
    db.execute(delete(AgentEmployeeAssignment).where(AgentEmployeeAssignment.employee_id == row.id))
    db.execute(update(WorkforceTask).where(WorkforceTask.employee_id == row.id).values(employee_id=None))
    _record(db, row.restaurant_id, "employee", row.id, "disabled", user, actor, branch_id=row.branch_id)
    db.commit()
    return None


@router.get("/agents")
def list_restaurant_agents(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user), branch_id: int | None = None):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "agents.view")
    branch_id = _check_branch(db, restaurant.id, branch_id, membership)
    rows = db.scalars(select(RestaurantAgent).where(RestaurantAgent.restaurant_id == restaurant.id,
        RestaurantAgent.branch_id == branch_id)).all()
    by_slug = {row.slug: row for row in rows}
    output = []
    for slug, definition in PRODUCT_AGENTS.items():
        row = by_slug.get(slug)
        if membership and membership.role == "employee":
            assigned = db.scalar(select(AgentEmployeeAssignment.id).where(
                AgentEmployeeAssignment.agent_id == row.id,
                AgentEmployeeAssignment.employee_id == membership.id)) if row else None
            if not assigned:
                continue
        assignments = db.scalars(select(AgentEmployeeAssignment).where(AgentEmployeeAssignment.agent_id == row.id)).all() if row else []
        executions = select(AgentExecution).where(
            AgentExecution.restaurant_id == restaurant.id, AgentExecution.agent_name == definition["name"])
        if membership and membership.branch_id is not None:
            branch_tasks = select(WorkforceTask.id).where(WorkforceTask.restaurant_id == restaurant.id,
                or_(WorkforceTask.branch_id == membership.branch_id, WorkforceTask.branch_id.is_(None)))
            executions = executions.where(AgentExecution.task_id.in_(branch_tasks))
        if membership and membership.role == "employee":
            assigned_agents = select(AgentEmployeeAssignment.agent_id).where(AgentEmployeeAssignment.employee_id == membership.id)
            employee_tasks = select(WorkforceTask.id).where(WorkforceTask.restaurant_id == restaurant.id,
                or_(WorkforceTask.employee_id == membership.id, WorkforceTask.agent_id.in_(assigned_agents)))
            executions = executions.where(AgentExecution.task_id.in_(employee_tasks))
        execution_rows = executions.subquery()
        execution_count = db.scalar(select(func.count()).select_from(execution_rows)) or 0
        status_counts = db.execute(select(execution_rows.c.status, func.count()).group_by(execution_rows.c.status)).all()
        task_count = db.scalar(select(func.count()).select_from(WorkforceTask).where(
            WorkforceTask.agent_id == row.id if row else WorkforceTask.id == -1)) or 0
        completed_tasks = db.scalar(select(func.count()).select_from(WorkforceTask).where(
            WorkforceTask.agent_id == row.id, WorkforceTask.status == "completed")) if row else 0
        output.append({
            "id": row.id if row else None, "restaurant_id": restaurant.id, "branch_id": branch_id,
            "slug": slug, "name": row.name if row else definition["name"],
            "description": row.description if row else definition["instructions"],
            "role": row.role if row else definition["name"],
            "responsibilities": row.responsibilities if row else [definition["instructions"]],
            "status": row.status if row else "active",
            "permissions": row.permissions if row else ["task.execute", "task.create", "task.comment"],
            "approval_required": row.approval_required if row else True,
            "approval_actions": row.approval_actions if row else sorted(PROTECTED_ACTIONS),
            "assigned_employees": [{"id": a.employee_id, "is_primary": a.is_primary} for a in assignments],
            "primary_employee_id": next((a.employee_id for a in assignments if a.is_primary), None),
            "execution_count": execution_count,
            "execution_stats": {"completed": next((count for state, count in status_counts if state == "completed"), 0),
                                "failed": next((count for state, count in status_counts if state == "failed"), 0)},
            "task_count": task_count, "completed_tasks": completed_tasks or 0,
        })
    return output


@router.put("/agents/{slug}")
def update_restaurant_agent(slug: str, payload: AgentSettingsUpdate, restaurant_id: int,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user), branch_id: int | None = None):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "agents.manage")
    branch_id = _check_branch(db, restaurant.id, branch_id, membership)
    row = _agent_profile(db, restaurant.id, slug, branch_id, create=True)
    values = payload.model_dump(exclude_unset=True)
    if "permissions" in values and not set(values["permissions"] or []).issubset(AGENT_PERMISSIONS):
        _http(422, "AI agent permissions contain unsupported capabilities")
    if "approval_actions" in values and not set(values["approval_actions"] or []).issubset(ALLOWED_ACTIONS):
        _http(422, "Approval action is unsupported")
    for key, value in values.items():
        if value is not None:
            setattr(row, key, value.strip() if isinstance(value, str) else value)
    _record(db, restaurant.id, "agent", row.id, "settings_updated", user, membership, row, branch_id)
    db.commit(); db.refresh(row)
    return {"id": row.id, "slug": row.slug, "name": row.name, "description": row.description,
            "role": row.role, "responsibilities": row.responsibilities, "status": row.status,
            "permissions": row.permissions, "approval_required": row.approval_required,
            "approval_actions": row.approval_actions, "branch_id": row.branch_id}


@router.put("/agents/{slug}/assignments")
def assign_agent_employees(slug: str, payload: AgentAssignmentsUpdate, restaurant_id: int,
                           db: Session = Depends(get_db), user: User = Depends(get_current_user), branch_id: int | None = None):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "agents.assign")
    branch_id = _check_branch(db, restaurant.id, branch_id, membership)
    employee_ids = set(payload.employee_ids)
    if len(employee_ids) != len(payload.employee_ids):
        _http(422, "Employee assignments must not contain duplicates")
    if payload.primary_employee_id is not None and payload.primary_employee_id not in employee_ids:
        _http(422, "Primary employee must be included in the assignment list")
    for employee_id in employee_ids:
        employee = _employee(db, restaurant.id, employee_id, branch_id)
        if membership and membership.role == "employee" and employee.id != membership.id:
            _http(403, "You cannot assign another employee")
    row = _agent_profile(db, restaurant.id, slug, branch_id, create=True)
    db.execute(delete(AgentEmployeeAssignment).where(AgentEmployeeAssignment.agent_id == row.id))
    for employee_id in sorted(employee_ids):
        db.add(AgentEmployeeAssignment(restaurant_id=restaurant.id, agent_id=row.id,
            employee_id=employee_id, is_primary=employee_id == payload.primary_employee_id))
    _record(db, restaurant.id, "agent", row.id, "employees_assigned", user, membership, row, branch_id,
            details={"employee_ids": sorted(employee_ids), "primary_employee_id": payload.primary_employee_id})
    db.commit()
    return {"agent_id": row.id, "slug": row.slug, "employee_ids": sorted(employee_ids),
            "primary_employee_id": payload.primary_employee_id}


@router.get("/tasks")
def list_tasks(restaurant_id: int, status_filter: str | None = Query(default=None, alias="status"),
               db: Session = Depends(get_db), user: User = Depends(get_current_user), branch_id: int | None = None):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "tasks.view")
    branch_id = _check_branch(db, restaurant.id, branch_id, membership)
    query = select(WorkforceTask).where(WorkforceTask.restaurant_id == restaurant.id)
    if membership and membership.branch_id is not None:
        query = query.where(or_(WorkforceTask.branch_id == membership.branch_id, WorkforceTask.branch_id.is_(None)))
    elif branch_id is not None:
        query = query.where(WorkforceTask.branch_id == branch_id)
    if membership and membership.role == "employee":
        assigned_agent_ids = select(AgentEmployeeAssignment.agent_id).where(AgentEmployeeAssignment.employee_id == membership.id)
        query = query.where(or_(WorkforceTask.employee_id == membership.id, WorkforceTask.agent_id.in_(assigned_agent_ids)))
    if status_filter:
        query = query.where(WorkforceTask.status == status_filter)
    rows = db.scalars(query.order_by(WorkforceTask.due_at.is_(None), WorkforceTask.due_at, WorkforceTask.created_at.desc())).all()
    return [_task_payload(db, row) for row in rows]


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, payload.restaurant_id, user, "tasks.create")
    if membership and (payload.employee_id is not None or payload.agent_slug is not None or payload.branch_id is not None):
        if "tasks.assign" not in _membership_permissions(membership):
            _http(403, "You do not have permission to assign tasks")
    branch_id = _check_branch(db, restaurant.id, payload.branch_id, membership)
    employee = _employee(db, restaurant.id, payload.employee_id, branch_id)
    agent = _agent_profile(db, restaurant.id, payload.agent_slug, branch_id, create=True) if payload.agent_slug else None
    if agent and agent.status != "active":
        _http(409, "Paused or disabled AI agents cannot receive tasks")
    if agent and agent.branch_id not in {None, branch_id}:
        _http(422, "AI agent is assigned to a different branch")
    requires_approval = payload.action_type in PROTECTED_ACTIONS or bool(agent and (
        agent.approval_required or payload.action_type in (agent.approval_actions or [])))
    row = WorkforceTask(restaurant_id=restaurant.id, branch_id=branch_id,
        agent_id=agent.id if agent else None, employee_id=employee.id if employee else None,
        created_by_user_id=user.id, title=payload.title.strip(), description=payload.description.strip(),
        action_type=payload.action_type, priority=payload.priority, status="pending",
        due_at=payload.due_at, requires_approval=requires_approval)
    db.add(row); db.flush()
    _record(db, restaurant.id, "task", row.id, "created", user, membership, branch_id=branch_id,
            details={"title": row.title, "requires_approval": requires_approval})
    db.commit(); db.refresh(row)
    return _task_payload(db, row, detailed=True)


def _get_task(db: Session, task_id: int, user: User, permission: str = "tasks.view"):
    task = db.scalar(select(WorkforceTask).where(WorkforceTask.id == task_id))
    if task is None:
        _http(404, "Task not found")
    restaurant, membership = restaurant_scope(db, task.restaurant_id, user, permission)
    if membership:
        _check_branch(db, restaurant.id, task.branch_id, membership)
        if membership.role == "employee":
            is_assigned_agent = task.agent_id is not None and db.scalar(select(AgentEmployeeAssignment.id).where(
                AgentEmployeeAssignment.agent_id == task.agent_id, AgentEmployeeAssignment.employee_id == membership.id)) is not None
            if task.employee_id != membership.id and not is_assigned_agent:
                _http(404, "Task not found")
    return task, membership


@router.get("/tasks/{task_id}")
def get_task(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task, _ = _get_task(db, task_id, user)
    return _task_payload(db, task, detailed=True)


@router.patch("/tasks/{task_id}")
def update_task(task_id: int, payload: TaskUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task, membership = _get_task(db, task_id, user, "tasks.update")
    values = payload.model_dump(exclude_unset=True)
    if membership and membership.role == "employee" and any(key not in {"status"} for key in values):
        _http(403, "Employees can update task status; managers can edit task details and assignments")
    if any(key in values for key in ("employee_id", "agent_slug", "branch_id")):
        if membership and "tasks.assign" not in _membership_permissions(membership):
            _http(403, "You do not have permission to reassign this task")
        branch_id = _check_branch(db, task.restaurant_id, values.get("branch_id", task.branch_id), membership)
        if "branch_id" in values:
            values["branch_id"] = branch_id
        employee_id = values.get("employee_id", task.employee_id)
        _employee(db, task.restaurant_id, employee_id, branch_id)
        if "agent_slug" in values:
            slug = values.pop("agent_slug")
            agent = _agent_profile(db, task.restaurant_id, slug, branch_id, create=True) if slug else None
            if agent and agent.status != "active":
                _http(409, "Paused or disabled AI agents cannot receive tasks")
            values["agent_id"] = agent.id if agent else None
            task.requires_approval = task.requires_approval or bool(agent and agent.approval_required)
    requested_status = values.pop("status", None)
    if requested_status:
        transitions = {
            "pending": {"in_progress", "in_review"},
            "in_progress": {"in_review", "completed"},
            "rejected": {"in_progress"},
            "in_review": set(), "completed": set(),
        }
        if requested_status not in transitions.get(task.status, set()):
            _http(409, f"Task cannot transition from {task.status} to {requested_status}")
        if requested_status == "in_review" and not task.requires_approval:
            _http(409, "This task has no configured human approval requirement")
        if requested_status == "completed" and task.requires_approval:
            _http(409, "This task requires a human approval decision before completion")
        task.status = requested_status
        task.completed_at = datetime.now(timezone.utc) if requested_status == "completed" else None
    if "action_type" in values:
        action_type = values["action_type"]
        if action_type in PROTECTED_ACTIONS:
            task.requires_approval = True
    for key, value in values.items():
        if value is not None or key in {"employee_id", "agent_id", "branch_id", "due_at"}:
            setattr(task, key, value.strip() if isinstance(value, str) else value)
    _record(db, task.restaurant_id, "task", task.id, "updated", user, membership,
            branch_id=task.branch_id, details={"fields": sorted(payload.model_dump(exclude_unset=True))})
    db.commit(); db.refresh(task)
    return _task_payload(db, task, detailed=True)


@router.post("/tasks/{task_id}/comments", status_code=status.HTTP_201_CREATED)
def comment_on_task(task_id: int, payload: TaskCommentCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task, membership = _get_task(db, task_id, user, "tasks.comment")
    row = TaskComment(task_id=task.id, author_user_id=user.id,
        author_employee_id=membership.id if membership else None, body=payload.body.strip())
    db.add(row)
    _record(db, task.restaurant_id, "task", task.id, "commented", user, membership, branch_id=task.branch_id)
    db.commit(); db.refresh(row)
    return {"id": row.id, "task_id": task.id, "body": row.body, "author_user_id": row.author_user_id,
            "author_employee_id": row.author_employee_id, "created_at": row.created_at}


@router.post("/tasks/{task_id}/run-agent")
def run_task_agent(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task, membership = _get_task(db, task_id, user, "tasks.run_agent")
    if task.status not in {"pending", "in_progress"}:
        _http(409, "AI work can only be run on pending or in-progress tasks")
    if task.agent_id is None:
        _http(409, "Assign an AI agent before running agent work")
    agent = db.get(RestaurantAgent, task.agent_id)
    if agent is None or agent.status != "active" or "task.execute" not in (agent.permissions or []):
        _http(403, "The assigned AI agent is inactive or does not have task execution permission")
    from app.api.agents import execute_one
    from app.models.restaurant import Restaurant as RestaurantModel
    restaurant = db.get(RestaurantModel, task.restaurant_id)
    inputs = {
        "objective": task.title, "target_audience": restaurant.target_audience or "Local guests",
        "brief": task.description or task.title, "platform": "instagram",
        "language": restaurant.preferred_language, "start_date": "", "end_date": "",
        "budget": 0, "location": restaurant.location, "website": restaurant.website,
        "description": restaurant.description, "brand_tone": restaurant.brand_tone,
    }
    if agent.slug == "quality-assurance":
        inputs["content_bundle"] = {"task": task.title, "description": task.description}
    run = execute_one(agent.slug, db, user, restaurant, inputs, workflow_id=f"task-{task.id}", task_id=task.id)
    if run["status"] != "completed":
        _record(db, task.restaurant_id, "task", task.id, "agent_failed", user, membership, agent, task.branch_id,
                details={"error": run.get("error", "Agent execution failed")[:300]})
        db.commit()
        return {"task": _task_payload(db, task, detailed=True), "execution": run}
    task.status = "in_review" if task.requires_approval else "in_progress"
    if task.requires_approval:
        result_body = "AI agent output for human review:\n" + json.dumps(run["output"], ensure_ascii=False, indent=2)
    else:
        result_body = "AI agent output:\n" + json.dumps(run["output"], ensure_ascii=False, indent=2)
    db.add(TaskComment(task_id=task.id, author_agent_id=agent.id, body=result_body))
    _record(db, task.restaurant_id, "task", task.id, "agent_completed", user, membership, agent,
            task.branch_id, details={"execution_id": run["id"], "review_required": task.requires_approval})
    db.commit(); db.refresh(task)
    return {"task": _task_payload(db, task, detailed=True), "execution": run}


@router.post("/tasks/{task_id}/approval")
def decide_task(task_id: int, payload: TaskDecision, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task, membership = _get_task(db, task_id, user, "tasks.review")
    if not task.requires_approval:
        _http(409, "This task does not require an approval decision")
    if task.status != "in_review":
        _http(409, "Only tasks in review can be approved or rejected")
    decision = TaskApproval(task_id=task.id, reviewer_user_id=user.id,
        decision=payload.decision, notes=payload.notes.strip())
    db.add(decision)
    if payload.decision == "approved":
        task.status = "completed"
        task.completed_at = datetime.now(timezone.utc)
    elif payload.decision == "rejected":
        task.status = "rejected"
        task.completed_at = None
    else:
        task.status = "in_progress"
        task.completed_at = None
    _record(db, task.restaurant_id, "task", task.id, f"approval_{payload.decision}", user, membership,
            branch_id=task.branch_id, details={"notes": payload.notes.strip()})
    db.commit(); db.refresh(decision); db.refresh(task)
    return {"approval": {"id": decision.id, "task_id": task.id, "decision": decision.decision,
                          "reviewer_user_id": decision.reviewer_user_id, "notes": decision.notes,
                          "created_at": decision.created_at},
            "task": _task_payload(db, task, detailed=True)}


@router.get("/activity")
def list_activity(restaurant_id: int, limit: int = Query(default=100, ge=1, le=300),
                  db: Session = Depends(get_db), user: User = Depends(get_current_user), branch_id: int | None = None):
    restaurant, membership = restaurant_scope(db, restaurant_id, user, "activity.view")
    branch_id = _check_branch(db, restaurant.id, branch_id, membership)
    query = select(WorkforceActivity).where(WorkforceActivity.restaurant_id == restaurant.id)
    if membership and membership.branch_id is not None:
        query = query.where(or_(WorkforceActivity.branch_id == membership.branch_id, WorkforceActivity.branch_id.is_(None)))
    elif branch_id is not None:
        query = query.where(WorkforceActivity.branch_id == branch_id)
    rows = db.scalars(query.order_by(WorkforceActivity.created_at.desc()).limit(limit)).all()
    return [{"id": x.id, "restaurant_id": x.restaurant_id, "branch_id": x.branch_id,
        "actor_user_id": x.actor_user_id, "actor_employee_id": x.actor_employee_id,
        "actor_agent_id": x.actor_agent_id, "entity_type": x.entity_type, "entity_id": x.entity_id,
        "action": x.action, "details": x.details or {}, "created_at": x.created_at} for x in rows]
