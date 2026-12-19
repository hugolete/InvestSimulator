from logging.config import fileConfig

from sqlalchemy import create_engine
from sqlalchemy import pool

from alembic import context

# Same URL as the app: DATABASE_URL env var if set, otherwise api/db/invest_simulator.db.
# Lets us point Alembic at a copy of the VPS database: DATABASE_URL=sqlite:///path/to/copy.db alembic ...
from api.db.db import SQLALCHEMY_DATABASE_URL
from api.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

# sqlalchemy.url explicite (api.scripts.migrate, tests) sinon l'URL de l'appli ; la CLI alembic n'est pas affectée
DB_URL = config.get_main_option("sqlalchemy.url") or SQLALCHEMY_DATABASE_URL


def _sqlite_affinity(type_name: str) -> str:
    """SQLite column affinity rules (https://www.sqlite.org/datatype3.html §3.1)."""
    name = type_name.upper()

    if "INT" in name:
        return "INTEGER"

    if "CHAR" in name or "CLOB" in name or "TEXT" in name:
        return "TEXT"

    if "BLOB" in name or not name:
        return "BLOB"

    if "REAL" in name or "FLOA" in name or "DOUB" in name:
        return "REAL"

    return "NUMERIC"


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    """Only report a type change when SQLite would actually store the value differently.

    REAL / FLOAT / DOUBLE PRECISION and TEXT / VARCHAR are the same thing in SQLite: without this,
    every autogenerate would propose rebuilding tables for nothing.
    """
    if context.dialect.name != "sqlite":
        return None

    inspected = _sqlite_affinity(str(inspected_type))
    expected = _sqlite_affinity(str(metadata_type.compile(dialect=context.dialect)))

    return inspected != expected


def run_migrations_offline() -> None:
    """Generate the SQL without connecting (alembic upgrade --sql)."""
    context.configure(
        url=DB_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=compare_type,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run the migrations against the database."""
    connectable = create_engine(DB_URL, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite can't ALTER most things: batch mode rebuilds the table (copy, drop, rename) when needed
            render_as_batch=True,
            # Also detect column type changes, but only real ones for SQLite (see compare_type above)
            compare_type=compare_type,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
