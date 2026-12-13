"""Persist single-use, user-bound Meta OAuth state."""
from alembic import op
import sqlalchemy as sa


revision = "0018_meta_oauth_state"
down_revision = "0017_user_roles_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("social_connections"):
        raise RuntimeError("Cannot upgrade Meta OAuth schema: social_connections table is missing.")

    # Revision 0018 was not applied to production, and may also encounter
    # databases where individual nullable expiry columns were added manually.
    # Inspect before each additive operation so upgrade is safe to retry.
    present_columns = {column["name"] for column in inspector.get_columns("social_connections")}
    for column in (
        sa.Column("instagram_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("page_token_expires_at", sa.DateTime(timezone=True), nullable=True),
    ):
        if column.name not in present_columns:
            op.add_column("social_connections", column)
            present_columns.add(column.name)

    inspector = sa.inspect(bind)
    if not inspector.has_table("meta_oauth_states"):
        op.create_table(
            "meta_oauth_states",
            sa.Column("nonce_hash", sa.String(length=64), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("purpose", sa.String(length=32), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        )
    else:
        existing_state_columns = {column["name"] for column in inspector.get_columns("meta_oauth_states")}
        required_state_columns = {"nonce_hash", "user_id", "purpose", "expires_at", "consumed_at"}
        missing_state_columns = required_state_columns - existing_state_columns
        if missing_state_columns:
            names = ", ".join(sorted(missing_state_columns))
            raise RuntimeError(f"Cannot safely reconcile partial meta_oauth_states table; missing columns: {names}.")

    inspector = sa.inspect(bind)
    existing_indexes = {index["name"] for index in inspector.get_indexes("meta_oauth_states")}
    for name, columns in (
        ("ix_meta_oauth_states_user_id", ["user_id"]),
        ("ix_meta_oauth_states_expires_at", ["expires_at"]),
    ):
        if name not in existing_indexes:
            op.create_index(name, "meta_oauth_states", columns)


def downgrade() -> None:
    op.drop_index("ix_meta_oauth_states_expires_at", table_name="meta_oauth_states")
    op.drop_index("ix_meta_oauth_states_user_id", table_name="meta_oauth_states")
    op.drop_table("meta_oauth_states")
    op.drop_column("social_connections", "page_token_expires_at")
    op.drop_column("social_connections", "user_token_expires_at")
