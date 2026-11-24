"""Add restaurant profile fields, menus, and social drafts."""
from alembic import op
import sqlalchemy as sa

revision = "0008_restaurant_menus_social"
down_revision = "0007_campaign_approvals"
branch_labels = None
depends_on = None

def upgrade() -> None:
    for name, typ, default in [
        ("address", sa.String(400), ""), ("phone", sa.String(50), ""),
        ("opening_hours", sa.JSON(), "{}"), ("status", sa.String(30), "active"),
        ("logo_url", sa.String(500), ""), ("cover_url", sa.String(500), ""),
    ]:
        op.add_column("restaurants", sa.Column(name, typ, nullable=False, server_default=default))
    op.create_table("menu_categories",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False), sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"))
    op.create_index("ix_menu_categories_restaurant_id", "menu_categories", ["restaurant_id"])
    op.create_table("menu_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("menu_categories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False), sa.Column("description", sa.String(1000), nullable=False, server_default=""),
        sa.Column("price", sa.Float(), nullable=False), sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column("photo_url", sa.String(500), nullable=False, server_default=""), sa.Column("available", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.create_index("ix_menu_items_restaurant_id", "menu_items", ["restaurant_id"])
    op.create_index("ix_menu_items_category_id", "menu_items", ["category_id"])
    op.create_table("social_posts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("restaurant_id", sa.Integer(), sa.ForeignKey("restaurants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False), sa.Column("caption", sa.Text(), nullable=False, server_default=""),
        sa.Column("image_url", sa.String(500), nullable=False, server_default=""), sa.Column("scheduled_at", sa.String(40), nullable=False, server_default=""),
        sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_social_posts_restaurant_id", "social_posts", ["restaurant_id"])
    op.create_index("ix_social_posts_owner_user_id", "social_posts", ["owner_user_id"])

def downgrade() -> None:
    op.drop_table("social_posts")
    op.drop_table("menu_items")
    op.drop_table("menu_categories")
    for name in ("cover_url", "logo_url", "status", "opening_hours", "phone", "address"):
        op.drop_column("restaurants", name)
