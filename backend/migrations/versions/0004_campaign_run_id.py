"""Add unique identifiers for campaign execution attempts."""
from uuid import uuid4
from alembic import op
import sqlalchemy as sa

revision = "0004_campaign_run_id"
down_revision = "0003_campaign_run_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("run_id", sa.String(length=36), nullable=True))
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT id FROM campaigns WHERE run_id IS NULL")).all()
    for (campaign_id,) in rows:
        connection.execute(
            sa.text("UPDATE campaigns SET run_id = :run_id WHERE id = :campaign_id"),
            {"run_id": str(uuid4()), "campaign_id": campaign_id},
        )
    op.create_index("ix_campaigns_run_id", "campaigns", ["run_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_campaigns_run_id", table_name="campaigns")
    op.drop_column("campaigns", "run_id")
