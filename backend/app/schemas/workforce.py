from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


EmployeeRole = Literal["restaurant_admin", "restaurant_manager", "department_manager", "employee"]
TaskPriority = Literal["low", "normal", "high", "urgent"]
TaskAction = Literal["work", "publish_social_post", "launch_campaign", "send_customer_communication", "operational_change"]
TaskStatus = Literal["pending", "in_progress", "in_review", "completed", "rejected"]


class BranchCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(default="", max_length=400)


class BranchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    address: str | None = Field(default=None, max_length=400)
    status: Literal["active", "paused", "closed"] | None = None


class EmployeeInvite(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    job_title: str = Field(default="", max_length=120)
    profile: dict = Field(default_factory=dict)
    role: EmployeeRole = "employee"
    branch_id: int | None = None
    permissions: list[str] | None = Field(default=None, max_length=20)


class EmployeeUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    job_title: str | None = Field(default=None, max_length=120)
    profile: dict | None = None
    role: EmployeeRole | None = None
    branch_id: int | None = None
    permissions: list[str] | None = Field(default=None, max_length=20)
    status: Literal["active", "disabled"] | None = None


class InvitationAccept(BaseModel):
    token: str = Field(min_length=32, max_length=200)
    password: str | None = Field(default=None, min_length=12, max_length=1024)


class AgentSettingsUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    role: str | None = Field(default=None, max_length=120)
    responsibilities: list[str] | None = Field(default=None, max_length=20)
    status: Literal["active", "paused", "disabled"] | None = None
    permissions: list[str] | None = Field(default=None, max_length=20)
    approval_required: bool | None = None
    approval_actions: list[TaskAction] | None = Field(default=None, max_length=5)


class AgentAssignmentsUpdate(BaseModel):
    employee_ids: list[int] = Field(max_length=100)
    primary_employee_id: int | None = None


class TaskCreate(BaseModel):
    restaurant_id: int
    branch_id: int | None = None
    agent_slug: str | None = Field(default=None, max_length=80)
    employee_id: int | None = None
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=10000)
    action_type: TaskAction = "work"
    priority: TaskPriority = "normal"
    due_at: datetime | None = None


class TaskUpdate(BaseModel):
    branch_id: int | None = None
    agent_slug: str | None = Field(default=None, max_length=80)
    employee_id: int | None = None
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    action_type: TaskAction | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    status: Literal["in_progress", "in_review", "completed"] | None = None


class TaskCommentCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class TaskDecision(BaseModel):
    decision: Literal["approved", "rejected", "changes_requested"]
    notes: str = Field(default="", max_length=4000)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    restaurant_id: int
    branch_id: int | None
    agent_id: int | None
    employee_id: int | None
    created_by_user_id: int
    title: str
    description: str
    action_type: str
    priority: str
    status: str
    due_at: datetime | None
    requires_approval: bool
    created_at: datetime
    completed_at: datetime | None
    updated_at: datetime
