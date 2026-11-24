"""Track expiry only when Meta returns token lifetime metadata."""
from alembic import op
import sqlalchemy as sa

revision = "0014_instagram_token_expiry"
down_revision = "0013_generated_images"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "social_connections",
        sa.Column("instagram_token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("social_connections", "instagram_token_expires_at")
