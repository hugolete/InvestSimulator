from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def get_alembic_config(url: str | None = None) -> Config:
    """Config Alembic construite depuis l'emplacement de ce fichier (pas depuis le répertoire courant)."""
    cfg = Config(str(ALEMBIC_INI))

    if url:
        # % est un caractère spécial dans les valeurs de configparser
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

    return cfg


def get_head_revision() -> str | None:
    """Dernière révision connue du code."""
    return ScriptDirectory.from_config(get_alembic_config()).get_current_head()


def get_db_revision(engine) -> str | None:
    """Révision enregistrée dans la base (None si aucune)."""
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def check_schema_is_current(engine) -> None:
    """Lève RuntimeError si la base n'est pas à la révision attendue par le code (ignoré pour SQLite en mémoire)."""
    if engine.url.get_backend_name() == "sqlite" and engine.url.database in (None, "", ":memory:"):
        return

    current = get_db_revision(engine)
    head = get_head_revision()

    if current != head:
        raise RuntimeError(f"DB at {current}, code expects {head}: run `python -m api.scripts.migrate`")
