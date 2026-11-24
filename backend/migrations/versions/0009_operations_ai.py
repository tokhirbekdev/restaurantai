"""Add owner-scoped reviews, reservations, and AI execution history."""
from alembic import op
import sqlalchemy as sa

revision = "0009_operations_ai"
down_revision = "0008_restaurant_menus_social"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_name", sa.String(160), nullable=False), sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=False, server_default=""), sa.Column("source", sa.String(40), nullable=False, server_default="manual"),
        sa.Column("response", sa.Text(), nullable=False, server_default=""), sa.Column("responded_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    for col in ("restaurant_id", "owner_user_id"):
        op.create_index(f"ix_reviews_{col}", "reviews", [col])
    op.create_table("reservations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_name", sa.String(160), nullable=False), sa.Column("contact", sa.String(254), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False), sa.Column("guests", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="confirmed"), sa.Column("notes", sa.String(1000), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    for col in ("restaurant_id", "owner_user_id", "starts_at"):
        op.create_index(f"ix_reservations_{col}", "reservations", [col])
    op.create_table("agent_executions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_name", sa.String(60), nullable=False), sa.Column("status", sa.String(20), nullable=False),
        sa.Column("provider", sa.String(30), nullable=False), sa.Column("mode", sa.String(30), nullable=False),
        sa.Column("input_data", sa.JSON(), nullable=False, server_default="{}"), sa.Column("output_data", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("error", sa.String(1000), nullable=False, server_default=""), sa.Column("workflow_id", sa.String(36), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    for col in ("owner_user_id", "restaurant_id", "agent_name", "workflow_id"):
        op.create_index(f"ix_agent_executions_{col}", "agent_executions", [col])

def downgrade() -> None:
    for col in ("workflow_id", "agent_name", "restaurant_id", "owner_user_id"):
        op.drop_index(f"ix_agent_executions_{col}", table_name="agent_executions")
    op.drop_table("agent_executions")
    for col in ("starts_at", "owner_user_id", "restaurant_id"):
        op.drop_index(f"ix_reservations_{col}", table_name="reservations")
    op.drop_table("reservations")
    for col in ("owner_user_id", "restaurant_id"):
        op.drop_index(f"ix_reviews_{col}", table_name="reviews")
    op.drop_table("reviews")
