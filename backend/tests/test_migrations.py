import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


MIGRATION_PATH = Path(__file__).parents[1] / "migrations" / "versions" / "0018_meta_oauth_state.py"
SPEC = importlib.util.spec_from_file_location("migration_0018_meta_oauth_state", MIGRATION_PATH)
MIGRATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATION)


def test_meta_oauth_migration_repairs_columns_idempotently_and_preserves_rows():
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql(
            """CREATE TABLE social_connections (
                id INTEGER PRIMARY KEY,
                owner_user_id INTEGER NOT NULL UNIQUE,
                user_token TEXT NOT NULL DEFAULT '',
                page_id VARCHAR(100) NOT NULL DEFAULT '',
                page_name VARCHAR(200) NOT NULL DEFAULT '',
                page_token TEXT NOT NULL DEFAULT '',
                instagram_id VARCHAR(100) NOT NULL DEFAULT '',
                instagram_username VARCHAR(200) NOT NULL DEFAULT '',
                instagram_token TEXT NOT NULL DEFAULT '',
                instagram_token_expires_at DATETIME,
                user_token_expires_at DATETIME,
                connected_at DATETIME
            )"""
        )
        connection.exec_driver_sql(
            "INSERT INTO social_connections (id, owner_user_id, user_token) VALUES (1, 41, 'existing-token')"
        )

        with Operations.context(MigrationContext.configure(connection)):
            MIGRATION.upgrade()
            MIGRATION.upgrade()

        inspector = sa.inspect(connection)
        column_names = {column["name"] for column in inspector.get_columns("social_connections")}
        assert {
            "instagram_token_expires_at",
            "user_token_expires_at",
            "page_token_expires_at",
        } <= column_names
        assert inspector.has_table("meta_oauth_states")
        assert {index["name"] for index in inspector.get_indexes("meta_oauth_states")} >= {
            "ix_meta_oauth_states_user_id",
            "ix_meta_oauth_states_expires_at",
        }
        assert connection.exec_driver_sql(
            "SELECT owner_user_id, user_token FROM social_connections WHERE id=1"
        ).one() == (41, "existing-token")

    engine.dispose()


def test_instagram_business_identity_migration_preserves_existing_connections():
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / "0019_instagram_business_identity.py"
    spec = importlib.util.spec_from_file_location("migration_0019_instagram_business_identity", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE social_connections (id INTEGER PRIMARY KEY, instagram_token TEXT NOT NULL DEFAULT '')"
        )
        connection.exec_driver_sql("INSERT INTO social_connections (id, instagram_token) VALUES (1, 'encrypted')")
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
        columns = {column["name"] for column in sa.inspect(connection).get_columns("social_connections")}
        assert {"instagram_client_business_id", "instagram_system_user_id"} <= columns
        assert connection.exec_driver_sql(
            "SELECT instagram_token, instagram_client_business_id, instagram_system_user_id FROM social_connections WHERE id=1"
        ).one() == ("encrypted", "", "")
    engine.dispose()
