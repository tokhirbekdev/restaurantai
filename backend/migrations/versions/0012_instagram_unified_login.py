"""Store Instagram Unified Login tokens separately from Facebook Page tokens."""
from alembic import op
import sqlalchemy as sa

revision = "0012_instagram_unified_login"
down_revision = "0011_meta_social"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("social_connections", sa.Column("instagram_token", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("social_connections", "instagram_token")
