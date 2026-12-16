"""Store Unified Login client business and system user IDs."""
from alembic import op
import sqlalchemy as sa


revision = "0019_instagram_business_identity"
down_revision = "0018_meta_oauth_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "social_connections",
        sa.Column("instagram_client_business_id", sa.String(length=100), nullable=False, server_default=""),
    )
    op.add_column(
        "social_connections",
        sa.Column("instagram_system_user_id", sa.String(length=100), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("social_connections", "instagram_system_user_id")
    op.drop_column("social_connections", "instagram_client_business_id")
