"""Scope restaurants and campaigns to their owning user."""
from alembic import op
import sqlalchemy as sa


revision = "0006_user_data_ownership"
down_revision = "0005_auth_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("restaurants") as batch:
        batch.add_column(sa.Column("owner_user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_restaurants_owner_user_id_users", "users", ["owner_user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_restaurants_owner_user_id", ["owner_user_id"])

    with op.batch_alter_table("campaigns") as batch:
        batch.add_column(sa.Column("owner_user_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_campaigns_owner_user_id_users", "users", ["owner_user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_campaigns_owner_user_id", ["owner_user_id"])


def downgrade() -> None:
    with op.batch_alter_table("campaigns") as batch:
        batch.drop_index("ix_campaigns_owner_user_id")
        batch.drop_constraint("fk_campaigns_owner_user_id_users", type_="foreignkey")
        batch.drop_column("owner_user_id")
    with op.batch_alter_table("restaurants") as batch:
        batch.drop_index("ix_restaurants_owner_user_id")
        batch.drop_constraint("fk_restaurants_owner_user_id_users", type_="foreignkey")
        batch.drop_column("owner_user_id")
