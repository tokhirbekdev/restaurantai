"""Add campaign workflow persistence."""
from alembic import op
import sqlalchemy as sa

revision = "0002_campaigns"
down_revision = "0001_restaurants"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("target_audience", sa.String(500), nullable=False),
        sa.Column("budget", sa.Float(), nullable=False),
        sa.Column("start_date", sa.String(10), nullable=False),
        sa.Column("end_date", sa.String(10), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="completed"),
        sa.Column("provider", sa.String(30), nullable=False, server_default="mock"),
        sa.Column("mode", sa.String(30), nullable=False, server_default="mock"),
        sa.Column("workflow_progress", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("agent_outputs", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("qa_feedback", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_campaigns_restaurant_id", "campaigns", ["restaurant_id"])
    op.create_index("ix_campaigns_id", "campaigns", ["id"])

def downgrade() -> None:
    op.drop_index("ix_campaigns_id", table_name="campaigns")
    op.drop_index("ix_campaigns_restaurant_id", table_name="campaigns")
    op.drop_table("campaigns")
