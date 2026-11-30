"""Add restaurant-scoped employee, agent configuration, task and approval records."""
from alembic import op
import sqlalchemy as sa

revision = "0015_ai_human_workforce"
down_revision = "0014_instagram_token_expiry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "branches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("address", sa.String(400), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("restaurant_id", "name", name="uq_branches_restaurant_name"),
    )
    op.create_index("ix_branches_restaurant_id", "branches", ["restaurant_id"])

    op.create_table(
        "employee_memberships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("full_name", sa.String(160), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("job_title", sa.String(120), nullable=False, server_default=""),
        sa.Column("profile", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("role", sa.String(30), nullable=False, server_default="employee"),
        sa.Column("permissions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="invited"),
        sa.Column("invite_token_hash", sa.String(64), nullable=True),
        sa.Column("invite_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("restaurant_id", "email", name="uq_employee_membership_restaurant_email"),
        sa.UniqueConstraint("restaurant_id", "user_id", name="uq_employee_membership_restaurant_user"),
        sa.UniqueConstraint("invite_token_hash", name="uq_employee_invite_token_hash"),
        sa.CheckConstraint("role IN ('restaurant_manager','department_manager','employee')", name="ck_employee_membership_role"),
        sa.CheckConstraint("status IN ('invited','active','disabled')", name="ck_employee_membership_status"),
    )
    for column in ("restaurant_id", "branch_id", "user_id"):
        op.create_index(f"ix_employee_memberships_{column}", "employee_memberships", [column])

    op.create_table(
        "restaurant_agents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id", ondelete="CASCADE"), nullable=True),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.String(1000), nullable=False, server_default=""),
        sa.Column("role", sa.String(120), nullable=False, server_default=""),
        sa.Column("responsibilities", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("permissions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("approval_actions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("restaurant_id", "branch_id", "slug", name="uq_restaurant_agent_branch_slug"),
        sa.CheckConstraint("status IN ('active','paused','disabled')", name="ck_restaurant_agent_status"),
    )
    for column in ("restaurant_id", "branch_id"):
        op.create_index(f"ix_restaurant_agents_{column}", "restaurant_agents", [column])

    op.create_table(
        "agent_employee_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.Integer(), sa.ForeignKey("restaurant_agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee_memberships.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("agent_id", "employee_id", name="uq_agent_employee_assignment"),
    )
    for column in ("restaurant_id", "agent_id", "employee_id"):
        op.create_index(f"ix_agent_employee_assignments_{column}", "agent_employee_assignments", [column])
    op.create_index("uq_agent_assignment_primary", "agent_employee_assignments", ["agent_id"], unique=True,
                    sqlite_where=sa.text("is_primary = 1"), postgresql_where=sa.text("is_primary = true"))

    op.create_table(
        "workforce_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id", ondelete="SET NULL"), nullable=True),
        sa.Column("agent_id", sa.Integer(), sa.ForeignKey("restaurant_agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("employee_id", sa.Integer(), sa.ForeignKey("employee_memberships.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("action_type", sa.String(40), nullable=False, server_default="work"),
        sa.Column("priority", sa.String(20), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("priority IN ('low','normal','high','urgent')", name="ck_workforce_task_priority"),
        sa.CheckConstraint("status IN ('pending','in_progress','in_review','completed','rejected')", name="ck_workforce_task_status"),
    )
    for column in ("restaurant_id", "branch_id", "agent_id", "employee_id", "created_by_user_id"):
        op.create_index(f"ix_workforce_tasks_{column}", "workforce_tasks", [column])
    op.create_index("ix_workforce_tasks_restaurant_status_due", "workforce_tasks", ["restaurant_id", "status", "due_at"])

    op.create_table(
        "task_comments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("workforce_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("author_employee_id", sa.Integer(), sa.ForeignKey("employee_memberships.id", ondelete="SET NULL"), nullable=True),
        sa.Column("author_agent_id", sa.Integer(), sa.ForeignKey("restaurant_agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    for column in ("task_id", "author_user_id", "author_employee_id", "author_agent_id"):
        op.create_index(f"ix_task_comments_{column}", "task_comments", [column])

    op.create_table(
        "task_approvals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("workforce_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewer_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("decision", sa.String(24), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("decision IN ('approved','rejected','changes_requested')", name="ck_task_approval_decision"),
    )
    for column in ("task_id", "reviewer_user_id"):
        op.create_index(f"ix_task_approvals_{column}", "task_approvals", [column])

    op.create_table(
        "workforce_activities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_employee_id", sa.Integer(), sa.ForeignKey("employee_memberships.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_agent_id", sa.Integer(), sa.ForeignKey("restaurant_agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(60), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    for column in ("restaurant_id", "branch_id", "actor_user_id", "actor_employee_id", "actor_agent_id"):
        op.create_index(f"ix_workforce_activities_{column}", "workforce_activities", [column])
    op.create_index("ix_workforce_activity_restaurant_created", "workforce_activities", ["restaurant_id", "created_at"])

    op.add_column("agent_executions", sa.Column("task_id", sa.Integer(), nullable=True))
    with op.batch_alter_table("agent_executions") as batch:
        batch.create_foreign_key("fk_agent_executions_task_id_workforce_tasks", "workforce_tasks", ["task_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_agent_executions_task_id", "agent_executions", ["task_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_executions_task_id", table_name="agent_executions")
    with op.batch_alter_table("agent_executions") as batch:
        batch.drop_constraint("fk_agent_executions_task_id_workforce_tasks", type_="foreignkey")
        batch.drop_column("task_id")
    for index in ("ix_workforce_activity_restaurant_created", "ix_workforce_activities_actor_agent_id",
                  "ix_workforce_activities_actor_employee_id", "ix_workforce_activities_actor_user_id",
                  "ix_workforce_activities_branch_id", "ix_workforce_activities_restaurant_id"):
        op.drop_index(index, table_name="workforce_activities")
    op.drop_table("workforce_activities")
    for index in ("ix_task_approvals_reviewer_user_id", "ix_task_approvals_task_id"):
        op.drop_index(index, table_name="task_approvals")
    op.drop_table("task_approvals")
    for index in ("ix_task_comments_author_agent_id", "ix_task_comments_author_employee_id",
                  "ix_task_comments_author_user_id", "ix_task_comments_task_id"):
        op.drop_index(index, table_name="task_comments")
    op.drop_table("task_comments")
    for index in ("ix_workforce_tasks_restaurant_status_due", "ix_workforce_tasks_created_by_user_id",
                  "ix_workforce_tasks_employee_id", "ix_workforce_tasks_agent_id", "ix_workforce_tasks_branch_id",
                  "ix_workforce_tasks_restaurant_id"):
        op.drop_index(index, table_name="workforce_tasks")
    op.drop_table("workforce_tasks")
    op.drop_index("uq_agent_assignment_primary", table_name="agent_employee_assignments")
    for column in ("employee_id", "agent_id", "restaurant_id"):
        op.drop_index(f"ix_agent_employee_assignments_{column}", table_name="agent_employee_assignments")
    op.drop_table("agent_employee_assignments")
    for column in ("branch_id", "restaurant_id"):
        op.drop_index(f"ix_restaurant_agents_{column}", table_name="restaurant_agents")
    op.drop_table("restaurant_agents")
    for column in ("user_id", "branch_id", "restaurant_id"):
        op.drop_index(f"ix_employee_memberships_{column}", table_name="employee_memberships")
    op.drop_table("employee_memberships")
    op.drop_index("ix_branches_restaurant_id", table_name="branches")
    op.drop_table("branches")
