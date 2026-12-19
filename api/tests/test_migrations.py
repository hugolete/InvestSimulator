import sqlite3

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from api.db import backup as backup_module
from api.db.backup import backup_db
from api.db.schema_check import check_schema_is_current, get_alembic_config, get_db_revision, get_head_revision
from api.scripts import migrate as migrate_module
from api.scripts.migrate import run_migrate


@pytest.fixture
def file_db(tmp_path):
    """URL d'une base SQLite fichier temporaire (Alembic ouvre ses propres connexions)."""
    return f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def engine_for():
    engines = []

    def make(url):
        engine = create_engine(url, poolclass=NullPool)
        engines.append(engine)

        return engine

    yield make

    for engine in engines:
        engine.dispose()


def previous_revision():
    script = ScriptDirectory.from_config(get_alembic_config())

    return script.get_revision(script.get_current_head()).down_revision


def baks(tmp_path):
    return list(tmp_path.glob("test.db.bak-*"))


def test_upgrade_head_then_check_clean(file_db):
    cfg = get_alembic_config(file_db)

    command.upgrade(cfg, "head")
    command.check(cfg)


def test_second_upgrade_is_noop(file_db, engine_for):
    cfg = get_alembic_config(file_db)

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")

    assert get_db_revision(engine_for(file_db)) == get_head_revision()


def test_startup_check_passes_at_head(file_db, engine_for):
    command.upgrade(get_alembic_config(file_db), "head")

    check_schema_is_current(engine_for(file_db))


def test_startup_check_fails_one_below(file_db, engine_for):
    cfg = get_alembic_config(file_db)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")

    with pytest.raises(RuntimeError, match="api.scripts.migrate"):
        check_schema_is_current(engine_for(file_db))


def test_startup_check_fails_on_unversioned_db(file_db, engine_for):
    sqlite3.connect(file_db.replace("sqlite:///", "")).close()

    with pytest.raises(RuntimeError, match="None"):
        check_schema_is_current(engine_for(file_db))


def test_startup_check_skipped_in_memory():
    engine = create_engine("sqlite://")

    check_schema_is_current(engine)


def test_backup_in_memory_raises():
    with pytest.raises(ValueError):
        backup_db("sqlite://")


def test_migrate_creates_valid_backup(file_db, tmp_path, engine_for):
    cfg = get_alembic_config(file_db)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")

    assert run_migrate(url=file_db) == 0

    files = baks(tmp_path)

    assert len(files) == 1

    with sqlite3.connect(files[0]) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    assert get_db_revision(engine_for(file_db)) == get_head_revision()


def test_migrate_fresh_install_no_backup(file_db, tmp_path, engine_for):
    assert run_migrate(url=file_db) == 0
    assert baks(tmp_path) == []
    assert get_db_revision(engine_for(file_db)) == get_head_revision()


def test_migrate_refuses_unstamped_db_with_tables(file_db, tmp_path, capsys):
    # Base créée avant Alembic : des tables, aucune révision -> refus clair, sans sauvegarde ni écriture
    path = file_db.removeprefix("sqlite:///")

    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")

    assert run_migrate(url=file_db) == 1
    assert run_migrate(check_only=True, url=file_db) == 1
    assert "non tamponnée" in capsys.readouterr().out
    assert baks(tmp_path) == []

    with sqlite3.connect(path) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    assert tables == {"users"}


def test_migrate_nothing_to_do_no_backup(file_db, tmp_path):
    command.upgrade(get_alembic_config(file_db), "head")

    assert run_migrate(url=file_db) == 0
    assert baks(tmp_path) == []


def test_migrate_aborts_when_backup_fails(file_db, tmp_path, engine_for, monkeypatch):
    cfg = get_alembic_config(file_db)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")

    def failing_backup(url=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(migrate_module, "backup_db", failing_backup)

    assert run_migrate(url=file_db) == 1
    assert get_db_revision(engine_for(file_db)) == previous_revision()
    assert baks(tmp_path) == []


def test_backup_integrity_failure_deletes_copy(file_db, tmp_path, monkeypatch):
    command.upgrade(get_alembic_config(file_db), "head")

    monkeypatch.setattr(backup_module, "_integrity_check", lambda conn: "corrupted")

    with pytest.raises(RuntimeError, match="integrity_check"):
        backup_db(file_db)

    assert baks(tmp_path) == []


def test_check_mode_exit_codes(file_db):
    cfg = get_alembic_config(file_db)

    assert run_migrate(check_only=True, url=file_db) == 1  # base inexistante

    command.upgrade(cfg, "head")

    assert run_migrate(check_only=True, url=file_db) == 0

    command.downgrade(cfg, "-1")

    assert run_migrate(check_only=True, url=file_db) == 1


def test_check_mode_does_not_create_missing_file(file_db, tmp_path):
    run_migrate(check_only=True, url=file_db)

    assert not (tmp_path / "test.db").exists()
