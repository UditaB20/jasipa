"""Lightweight additive schema migration.

JASIPA has no Alembic history, so existing SQLite/PostgreSQL installs are upgraded by adding any
column that the ORM models declare but the live table lacks. New columns are always nullable,
so this never rewrites or drops existing data.
"""
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.database.session import Base


def run_additive_migrations(engine: Engine) -> list[str]:
    # Import models so every table is registered on Base.metadata before create_all.
    from app.database import models  # noqa: F401
    from app.services import application_status  # noqa: F401  (registers the stage-change event listener)

    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    added = []
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing:
                continue
            column_type = column.type.compile(dialect=engine.dialect)
            with engine.begin() as connection:
                connection.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {column.name} {column_type}'))
            added.append(f"{table.name}.{column.name}")
    added.extend(_relax_candidate_email_uniqueness(engine))
    return added


def _relax_candidate_email_uniqueness(engine: Engine) -> list[str]:
    """candidates.email was unique when a candidate could hold one application; one person can now apply many times."""
    inspector = inspect(engine)
    if not inspector.has_table("candidates"):
        return []
    changed = []
    for index in inspector.get_indexes("candidates"):
        if index.get("unique") and index.get("column_names") == ["email"]:
            with engine.begin() as connection:
                connection.execute(text(f'DROP INDEX {index["name"]}'))
                connection.execute(text(f'CREATE INDEX {index["name"]} ON candidates (email)'))
            changed.append(f"candidates.email: dropped unique index {index['name']}")
    for constraint in inspector.get_unique_constraints("candidates"):
        if constraint.get("column_names") == ["email"] and engine.dialect.name != "sqlite":
            with engine.begin() as connection:
                connection.execute(text(f'ALTER TABLE candidates DROP CONSTRAINT {constraint["name"]}'))
            changed.append(f"candidates.email: dropped unique constraint {constraint['name']}")
    return changed
