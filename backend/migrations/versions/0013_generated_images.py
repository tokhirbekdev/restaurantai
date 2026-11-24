"""Add persistent, owner-scoped AI generated images."""
from alembic import op
import sqlalchemy as sa

revision = "0013_generated_images"
down_revision = "0012_instagram_unified_login"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generated_images",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_name", sa.String(80), nullable=False, unique=True),
        sa.Column("media_type", sa.String(40), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("style", sa.String(60), nullable=False),
        sa.Column("aspect_ratio", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_generated_images_restaurant_id", "generated_images", ["restaurant_id"])
    op.create_index("ix_generated_images_owner_user_id", "generated_images", ["owner_user_id"])


def downgrade() -> None:
    op.drop_index("ix_generated_images_owner_user_id", table_name="generated_images")
    op.drop_index("ix_generated_images_restaurant_id", table_name="generated_images")
    op.drop_table("generated_images")
