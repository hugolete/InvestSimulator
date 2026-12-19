"""Migration 0003_taxes : tables, colonnes, garde-fou, triggers, remplissage de tob_category, downgrade."""
import sqlite3

import pytest
from alembic import command

from api.db.schema_check import get_alembic_config


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "m3.db"


def cfg_for(path):
    return get_alembic_config(f"sqlite:///{path}")


def names(path, kind):
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


def columns(path, table):
    with sqlite3.connect(path) as conn:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def test_upgrade_creates_everything(db_path):
    command.upgrade(cfg_for(db_path), "head")

    assert {"tax_events", "tax_lots", "tax_lot_disposals", "tax_years", "tax_guard"} <= names(db_path, "table")
    assert {"tax_events_no_update", "tax_events_no_delete"} <= names(db_path, "trigger")
    assert "tax_regime" in columns(db_path, "users")
    assert {"tob_category", "is_fund"} <= columns(db_path, "assets")
    assert "usd_per_eur" in columns(db_path, "trades")

    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id, allow_delete FROM tax_guard").fetchall() == [(1, 0)]
        assert "ix_tax_lots_fifo" in names(db_path, "index")


def test_tob_category_filled_from_type(db_path):
    cfg = cfg_for(db_path)
    command.upgrade(cfg, "0002")

    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            "INSERT INTO assets (id, symbol, name, type) VALUES (?, ?, ?, ?)",
            [(1, "BTC", "Bitcoin", "crypto"), (4, "USD", "Dollar", "currency"),
             (60, "AAPL", "Apple", "stock"), (70, "SPY", "S&P", "etf")],
        )

    command.upgrade(cfg, "head")

    with sqlite3.connect(db_path) as conn:
        got = dict(conn.execute("SELECT symbol, tob_category FROM assets"))

    assert got == {"BTC": "none", "USD": "none", "AAPL": "stock", "SPY": "stock"}


def test_triggers_block_update_and_delete(db_path):
    command.upgrade(cfg_for(db_path), "head")

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO tax_events (user_id, tax_type, amount_eur_cents, amount_usd_cents, tax_year, created_at) "
            "VALUES (1, 'TOB', 100, 110, 2026, '2026-01-01')"
        )

        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE tax_events SET amount_eur_cents = 0")

        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM tax_events")

        conn.execute("UPDATE tax_guard SET allow_delete = 1")
        conn.execute("DELETE FROM tax_events")


def test_downgrade_then_upgrade(db_path):
    cfg = cfg_for(db_path)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0002")

    assert "tax_events" not in names(db_path, "table")
    assert "tax_regime" not in columns(db_path, "users")
    assert not {"tax_events_no_update", "tax_events_no_delete"} & names(db_path, "trigger")

    command.upgrade(cfg, "head")
    command.check(cfg)
