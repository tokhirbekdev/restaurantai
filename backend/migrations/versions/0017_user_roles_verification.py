"""Add explicit platform roles, account state, and email verification tokens."""
from alembic import op
import sqlalchemy as sa


revision = "0017_user_roles_verification"
down_revision = "0016_user_password_reset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("full_name", sa.String(length=160), nullable=False, server_default=""))
    op.add_column("users", sa.Column("platform_role", sa.String(length=20), nullable=False, server_default="standard"))
    op.add_column("users", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    # Existing accounts predate verification and are retained as trusted legacy accounts.
    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.true()))
    with op.batch_alter_table("users") as batch:
        batch.create_check_constraint("ck_users_platform_role", "platform_role IN ('standard','super_admin')")
    op.create_index("ix_users_platform_role", "users", ["platform_role"])
    op.create_index("ix_users_is_active", "users", ["is_active"])
    op.create_table(
        "user_email_verifications",
        sa.Column("token_hash", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_user_email_verifications_user_id", "user_email_verifications", ["user_id"])
    op.create_index("ix_user_email_verifications_expires_at", "user_email_verifications", ["expires_at"])
    with op.batch_alter_table("employee_memberships") as batch:
        batch.drop_constraint("ck_employee_membership_role", type_="check")
        batch.create_check_constraint(
            "ck_employee_membership_role",
            "role IN ('restaurant_manager','restaurant_admin','department_manager','employee')",
        )


def downgrade() -> None:
    # Preserve rows during downgrade; normalize the new role to its legacy equivalent first.
    op.execute("UPDATE employee_memberships SET role='restaurant_manager' WHERE role='restaurant_admin'")
    with op.batch_alter_table("employee_memberships") as batch:
        batch.drop_constraint("ck_employee_membership_role", type_="check")
        batch.create_check_constraint(
            "ck_employee_membership_role",
            "role IN ('restaurant_manager','department_manager','employee')",
        )
    op.drop_index("ix_user_email_verifications_expires_at", table_name="user_email_verifications")
    op.drop_index("ix_user_email_verifications_user_id", table_name="user_email_verifications")
    op.drop_table("user_email_verifications")
    op.drop_index("ix_users_is_active", table_name="users")
    op.drop_index("ix_users_platform_role", table_name="users")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_platform_role", type_="check")
    op.drop_column("users", "email_verified")
    op.drop_column("users", "is_active")
    op.drop_column("users", "platform_role")
    op.drop_column("users", "full_name")
