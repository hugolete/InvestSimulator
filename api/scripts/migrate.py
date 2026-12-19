"""Seul moyen de modifier le schéma de la vraie base : python -m api.scripts.migrate [--check]"""
import argparse
import sys

from alembic import command
from alembic.util.exc import CommandError
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import NullPool

from api.db.backup import backup_db, db_file_path
from api.db.db import SQLALCHEMY_DATABASE_URL
from api.db.schema_check import get_alembic_config, get_db_revision, get_head_revision


def _current_revision(url: str, db_exists: bool) -> str | None:
    """Révision de la base, sans créer le fichier s'il n'existe pas encore."""
    if not db_exists:
        return None

    engine = create_engine(url, poolclass=NullPool)

    try:
        return get_db_revision(engine)
    finally:
        engine.dispose()


def _has_app_tables(url: str) -> bool:
    """True si la base contient déjà des tables de l'appli (hors alembic_version)."""
    engine = create_engine(url, poolclass=NullPool)

    try:
        return any(name != "alembic_version" for name in inspect(engine).get_table_names())
    finally:
        engine.dispose()


UNSTAMPED_MESSAGE = (
    "Base non tamponnée : elle contient déjà des tables mais aucune révision Alembic (créée avant les migrations).\n"
    "La migrer recréerait des tables existantes. Vérifier à quelle révision son schéma correspond, puis la tamponner :\n"
    "  alembic stamp <révision>   (ex. 0002 si elle a déjà les colonnes de 0002)\n"
    "et relancer `python -m api.scripts.migrate`."
)


def _models_match(cfg) -> bool:
    """True si les modèles et la base sont alignés (alembic check)."""
    try:
        command.check(cfg)
    except CommandError as exc:
        print(f"Écart entre les modèles et la base : {exc}")

        return False

    return True


def run_migrate(check_only: bool = False, url: str | None = None) -> int:
    """Applique les migrations (ou, avec check_only, les vérifie en lecture seule). Retourne le code de sortie."""
    url = url or SQLALCHEMY_DATABASE_URL
    cfg = get_alembic_config(url)
    db_exists = db_file_path(url).exists()
    current = _current_revision(url, db_exists)
    head = get_head_revision()

    print(f"Révision de la base : {current}")
    print(f"Révision attendue (head) : {head}")

    if db_exists and current is None and _has_app_tables(url):
        print(UNSTAMPED_MESSAGE)

        return 1

    if check_only:
        if current != head:
            print("La base n'est pas à jour : lancer `python -m api.scripts.migrate`.")

            return 1

        return 0 if _models_match(cfg) else 1

    if current == head:
        print("Rien à faire : la base est déjà à jour.")

        return 0

    print("Rappel : arrêter invest-backend avant de migrer.")
    backup_path = None

    if db_exists:
        try:
            backup_path = backup_db(url)
        except Exception as exc:
            print(f"Sauvegarde impossible, migration annulée : {exc}")

            return 1

        print(f"Sauvegarde : {backup_path}")
    else:
        print("Base inexistante : création du schéma depuis 0001, pas de sauvegarde.")

    command.upgrade(cfg, "head")
    engine = create_engine(url, poolclass=NullPool)

    try:
        new_revision = get_db_revision(engine)
    finally:
        engine.dispose()

    if not _models_match(cfg):
        print("!!! ATTENTION : les modèles et la base ne concordent pas après la migration (pas de retour arrière automatique).")

        if backup_path:
            print(f"!!! Sauvegarde disponible : {backup_path}")

        print(f"Nouvelle révision : {new_revision}")

        return 1

    print(f"Nouvelle révision : {new_revision}")

    if backup_path:
        print(f"Sauvegarde : {backup_path}")

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migre le schéma de la base vers le head Alembic.")
    parser.add_argument("--check", action="store_true", help="lecture seule : code de sortie 1 si la base est en retard ou diffère")
    args = parser.parse_args(argv)

    return run_migrate(check_only=args.check)


if __name__ == "__main__":
    sys.exit(main())
