"""Create restaurants table."""
from alembic import op
import sqlalchemy as sa

revision = "0001_restaurants"
down_revision = None
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "restaurants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("restaurant_type", sa.String(80), nullable=False, server_default="Restaurant"),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("location", sa.String(180), nullable=False, server_default=""),
        sa.Column("website", sa.String(300), nullable=False, server_default=""),
        sa.Column("social_links", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("preferred_language", sa.String(40), nullable=False, server_default="English"),
        sa.Column("target_audience", sa.String(300), nullable=False, server_default=""),
        sa.Column("brand_tone", sa.String(160), nullable=False, server_default=""),
        sa.Column("marketing_goals", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    restaurants = sa.table(
        "restaurants",
        sa.column("name", sa.String), sa.column("restaurant_type", sa.String),
        sa.column("description", sa.Text), sa.column("location", sa.String),
        sa.column("website", sa.String), sa.column("social_links", sa.JSON),
        sa.column("preferred_language", sa.String), sa.column("target_audience", sa.String),
        sa.column("brand_tone", sa.String), sa.column("marketing_goals", sa.JSON),
    )
    op.bulk_insert(restaurants, [
        {"name": "Milda Kitchen", "restaurant_type": "Modern Latvian", "description": "Seasonal Latvian cooking with a contemporary point of view, rooted in the rhythm of Riga.", "location": "Riga, Latvia", "website": "https://example.com/milda", "social_links": {"instagram": "@mildakitchen"}, "preferred_language": "Latvian", "target_audience": "Riga locals, curious travelers, and thoughtful food lovers", "brand_tone": "Warm, confident, quietly contemporary", "marketing_goals": ["Grow local awareness", "Launch seasonal menu"]},
        {"name": "Riga Roast House", "restaurant_type": "Cafe", "description": "An independent coffee house built around exceptional beans, neighborhood energy, and slow mornings.", "location": "Riga, Latvia", "website": "https://example.com/roast-house", "social_links": {"instagram": "@rigaroasthouse"}, "preferred_language": "English", "target_audience": "Coffee curious locals, students, and remote workers", "brand_tone": "Curious, friendly, a little playful", "marketing_goals": ["Grow social following", "Increase weekday visits"]},
        {"name": "The Green Room", "restaurant_type": "Plant-forward dining", "description": "A relaxed, plant-forward dining room celebrating local produce and generous seasonal plates.", "location": "Jūrmala, Latvia", "website": "https://example.com/green-room", "social_links": {"instagram": "@thegreenroom.lv"}, "preferred_language": "Latvian", "target_audience": "Wellness-minded locals, young families, and weekend visitors", "brand_tone": "Grounded, generous, fresh", "marketing_goals": ["Build social following", "Improve repeat visits"]},
    ])

def downgrade() -> None:
    op.drop_table("restaurants")
