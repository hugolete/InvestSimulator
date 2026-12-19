import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import make_url

from api.db.db import SQLALCHEMY_DATABASE_URL


def db_file_path(url: str | None = None) -> Path:
    """Chemin du fichier SQLite pour une URL (par défaut : celle de l'appli). Lève ValueError pour une base en mémoire."""
    parsed = make_url(url or SQLALCHEMY_DATABASE_URL)

    if parsed.get_backend_name() != "sqlite":
        raise ValueError(f"Sauvegarde supportée uniquement pour SQLite (URL : {parsed.render_as_string(hide_password=True)})")

    if not parsed.database or parsed.database == ":memory:":
        raise ValueError("Impossible de sauvegarder une base SQLite en mémoire")

    return Path(parsed.database).resolve()


def _integrity_check(conn: sqlite3.Connection) -> str:
    """Résultat de PRAGMA integrity_check ('ok' si la base est saine)."""
    return conn.execute("PRAGMA integrity_check").fetchone()[0]


def backup_db(url: str | None = None) -> Path:
    """Copie cohérente de la base (API de sauvegarde en ligne de SQLite) dans <base>.bak-YYYYMMDD-HHMMSS.

    La copie est vérifiée avec PRAGMA integrity_check ; en cas d'échec elle est supprimée et une erreur est levée.
    """
    src_path = db_file_path(url)

    if not src_path.exists():
        raise FileNotFoundError(f"Base introuvable : {src_path}")

    dst_path = src_path.with_name(f"{src_path.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}")

    if dst_path.exists():
        raise FileExistsError(f"La sauvegarde existe déjà : {dst_path}")

    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)

    try:
        src.backup(dst)
        result = _integrity_check(dst)
    except Exception:
        dst.close()
        src.close()
        dst_path.unlink(missing_ok=True)

        raise

    dst.close()
    src.close()

    if result != "ok":
        dst_path.unlink(missing_ok=True)

        raise RuntimeError(f"integrity_check a échoué sur la sauvegarde ({result}), copie supprimée")

    return dst_path
