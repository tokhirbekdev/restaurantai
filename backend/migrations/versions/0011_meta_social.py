"""Add encrypted Meta connections and publishing history."""
from alembic import op
import sqlalchemy as sa

revision = "0011_meta_social"
down_revision = "0010_restaurant_contact_gallery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("social_posts", sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("social_posts", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("social_posts", sa.Column("platform_post_id", sa.String(180), nullable=False, server_default=""))
    op.add_column("social_posts", sa.Column("api_error", sa.Text(), nullable=False, server_default=""))
    op.create_table("social_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("user_token", sa.Text(), nullable=False, server_default=""),
        sa.Column("page_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("page_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("page_token", sa.Text(), nullable=False, server_default=""),
        sa.Column("instagram_id", sa.String(100), nullable=False, server_default=""),
        sa.Column("instagram_username", sa.String(200), nullable=False, server_default=""),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_social_connections_owner_user_id", "social_connections", ["owner_user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_social_connections_owner_user_id", table_name="social_connections")
    op.drop_table("social_connections")
    for name in ("api_error", "platform_post_id", "published_at", "approved_at"):
        op.drop_column("social_posts", name)
