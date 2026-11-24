"""Add owner-scoped human approval history for campaigns."""
from alembic import op
import sqlalchemy as sa


revision = "0007_campaign_approvals"
down_revision = "0006_user_data_ownership"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("approval_status", sa.String(length=30), nullable=False, server_default="pending_human_review"))
    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("reviewer", sa.String(length=254), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_approvals_campaign_id", "approvals", ["campaign_id"])
    op.create_index("ix_approvals_owner_user_id", "approvals", ["owner_user_id"])


def downgrade() -> None:
    op.drop_index("ix_approvals_owner_user_id", table_name="approvals")
    op.drop_index("ix_approvals_campaign_id", table_name="approvals")
    op.drop_table("approvals")
    op.drop_column("campaigns", "approval_status")
