"""Persist single-use, user-bound Meta OAuth state."""
from alembic import op
import sqlalchemy as sa


revision = "0018_meta_oauth_state"
down_revision = "0017_user_roles_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("social_connections", sa.Column("user_token_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("social_connections", sa.Column("page_token_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "meta_oauth_states",
        sa.Column("nonce_hash", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_meta_oauth_states_user_id", "meta_oauth_states", ["user_id"])
    op.create_index("ix_meta_oauth_states_expires_at", "meta_oauth_states", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_meta_oauth_states_expires_at", table_name="meta_oauth_states")
    op.drop_index("ix_meta_oauth_states_user_id", table_name="meta_oauth_states")
    op.drop_table("meta_oauth_states")
    op.drop_column("social_connections", "page_token_expires_at")
    op.drop_column("social_connections", "user_token_expires_at")
