"""Add expiring one-time account password reset tokens."""
from alembic import op
import sqlalchemy as sa


revision = "0016_user_password_reset"
down_revision = "0015_ai_human_workforce"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_password_resets",
        sa.Column("token_hash", sa.String(64), nullable=False, primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_user_password_resets_user_id", "user_password_resets", ["user_id"])
    op.create_index("ix_user_password_resets_expires_at", "user_password_resets", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_user_password_resets_expires_at", table_name="user_password_resets")
    op.drop_index("ix_user_password_resets_user_id", table_name="user_password_resets")
    op.drop_table("user_password_resets")
