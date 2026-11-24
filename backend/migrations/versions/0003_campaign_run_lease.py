"""Add campaign run lease timestamp for duplicate and interrupted retries."""
from alembic import op
import sqlalchemy as sa


revision = "0003_campaign_run_lease"
down_revision = "0002_campaigns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("run_started_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("campaigns", "run_started_at")
