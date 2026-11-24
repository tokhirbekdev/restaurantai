"""Add restaurant email and persistent gallery references."""
from alembic import op
import sqlalchemy as sa

revision = "0010_restaurant_contact_gallery"
down_revision = "0009_operations_ai"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("restaurants", sa.Column("email", sa.String(254), nullable=False, server_default=""))
    op.add_column("restaurants", sa.Column("gallery_urls", sa.JSON(), nullable=False, server_default="[]"))

def downgrade() -> None:
    op.drop_column("restaurants", "gallery_urls")
    op.drop_column("restaurants", "email")
