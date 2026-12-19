# SQLAlchemy (Users, Assets, UserAssets, Trades)
# Template de la DB

from sqlalchemy import (
    Column, Integer, String, ForeignKey, Float, DateTime, PrimaryKeyConstraint, DOUBLE_PRECISION,
    Boolean, Text, CheckConstraint, UniqueConstraint, Index,
)
from sqlalchemy import event, DDL
from sqlalchemy.orm import relationship, declarative_base
from datetime import datetime, timezone

Base = declarative_base()

# Table Users = profils
class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True)
    tax_regime = Column(String, nullable=True)  # "BE" = taxes belges, NULL = non taxé

    assets = relationship("UserAsset", back_populates="user")
    trades = relationship("Trade", back_populates="user")
    user_positions = relationship("UserPosition", back_populates="user")


# Table Assets = catalogue global des actifs
class Asset(Base):
    __tablename__ = "assets"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, unique=True, index=True)  # BTC, ETH, AAPL...
    name = Column(String)                             # Bitcoin, Apple...
    type = Column(String)                             # crypto, stock, fiat, etf...
    sector = Column(String)                           # secteur
    tob_category = Column(String, nullable=True)      # clé de TOB_CATEGORIES ; NULL = déduit de `type`
    is_fund = Column(Boolean, nullable=True)          # fonds / ETF (pas d'exonération dividendes)

    users = relationship("UserAsset", back_populates="asset")
    trades = relationship("Trade", back_populates="asset")
    user_positions = relationship("UserPosition", back_populates="asset")


# Table UserAssets = portefeuille actuel d’un user
class UserAsset(Base):
    __tablename__ = "user_assets"

    user_id = Column(Integer, ForeignKey("users.id"))
    asset_id = Column(Integer, ForeignKey("assets.id"))
    quantity = Column(Float, default=0.0)

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "asset_id"),
    )

    user = relationship("User", back_populates="assets")
    asset = relationship("Asset", back_populates="users")


# Table Trades = historique des opérations
class Trade(Base):
    __tablename__ = "trades"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    asset_id = Column(Integer, ForeignKey("assets.id"))
    side = Column(String)  # BUY ou SELL
    quantity = Column(Float)
    price = Column(Float)  # prix au moment du trade (en USD)
    timestamp = Column(DateTime, default=lambda: datetime.now(timezone.utc)) # date du trade en UTC
    comment = Column(String)
    usd_per_eur = Column(Float, nullable=True)  # taux EUR/USD utilisé pour les taxes de ce trade

    user = relationship("User", back_populates="trades")
    asset = relationship("Asset", back_populates="trades")


class UserPosition(Base):
    __tablename__ = "user_positions"

    user_id = Column(Integer, ForeignKey("users.id"))
    asset_id = Column(Integer, ForeignKey("assets.id"))
    quantity = Column(DOUBLE_PRECISION, default=0.0)
    pmp = Column(DOUBLE_PRECISION, default=0.0)
    total_cost = Column(DOUBLE_PRECISION, default=0.0)
    last_updated = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "asset_id"),
    )

    user = relationship("User", back_populates="user_positions")
    asset = relationship("Asset", back_populates="user_positions")


class Order(Base):
    __tablename__ = "orders"
    # AUTOINCREMENT : un id d'ordre supprimé n'est jamais réattribué (le bot et /cancel_order s'y réfèrent)
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    asset_id = Column(Integer, ForeignKey("assets.id"), nullable=False)

    order_type = Column(String, nullable=False)  # "STOP_LOSS" ou "TAKE_PROFIT"
    target_percentage = Column(Float)  # exemple : -7.5 ou 15.0
    trigger_price = Column(DOUBLE_PRECISION)  # Prix réel calculé à l'ouverture
    quantity = Column(DOUBLE_PRECISION)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    asset = relationship("Asset")
    user = relationship("User")


# ---------------------------------------------------------------------------
# Taxes belges (voir PLAN_belgian_taxes.md). Tous les montants d'argent des tables
# de taxes sont des ENTIERS en centimes (pas de dérive des flottants sur les sommes).
# ---------------------------------------------------------------------------

TAX_EVENT_TYPES = (
    "TOB", "CGT", "CGT_ADJ", "DIV_WHT_FOREIGN", "DIV_PM", "REGIME_CHANGE", "SETTLEMENT",
)


class TaxEvent(Base):
    """Registre des taxes dues : append-only (triggers SQLite dans la migration 0003)."""
    __tablename__ = "tax_events"
    __table_args__ = (
        CheckConstraint(
            "tax_type IN ('TOB','CGT','CGT_ADJ','DIV_WHT_FOREIGN','DIV_PM','REGIME_CHANGE','SETTLEMENT')",
            name="ck_tax_events_tax_type",
        ),
        UniqueConstraint("user_id", "request_id", name="uq_tax_events_user_request"),
        Index("ix_tax_events_user_year", "user_id", "tax_year"),
        Index("ix_tax_events_user_type", "user_id", "tax_type"),
        Index("ix_tax_events_user_asset", "user_id", "asset_id"),
        Index("ix_tax_events_trade", "trade_id"),
        {"sqlite_autoincrement": True},
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    trade_id = Column(Integer, ForeignKey("trades.id"), nullable=True)
    asset_id = Column(Integer, ForeignKey("assets.id"), nullable=True)
    tax_type = Column(String, nullable=False)
    amount_eur_cents = Column(Integer, nullable=False)  # + = dû en plus, - = dû en moins / payé
    amount_usd_cents = Column(Integer, nullable=False)
    usd_per_eur = Column(Float, nullable=True)
    base_usd = Column(Float, nullable=True)  # montant taxé (valeur du trade, plus-value…)
    rate = Column(Float, nullable=True)
    tax_year = Column(Integer, nullable=False)
    source = Column(String, nullable=True)  # SETTLEMENT : "frontend" | "discord" | "api"
    request_id = Column(String, nullable=True)  # idempotence du règlement
    details = Column(Text, nullable=True)  # JSON
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class TaxLot(Base):
    """Un lot FIFO par achat (tenu pour tous les profils, taxés ou non)."""
    __tablename__ = "tax_lots"
    __table_args__ = (
        CheckConstraint("qty_remaining >= 0", name="ck_tax_lots_remaining_positive"),
        CheckConstraint("qty_remaining <= qty_initial", name="ck_tax_lots_remaining_max"),
        UniqueConstraint("buy_trade_id", name="uq_tax_lots_buy_trade"),
        Index("ix_tax_lots_fifo", "user_id", "asset_id", "acquired_at"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    asset_id = Column(Integer, ForeignKey("assets.id"), nullable=False)
    buy_trade_id = Column(Integer, ForeignKey("trades.id"), nullable=False)
    acquired_at = Column(DateTime, nullable=False)
    qty_initial = Column(DOUBLE_PRECISION, nullable=False)
    qty_remaining = Column(DOUBLE_PRECISION, nullable=False)
    unit_cost_usd = Column(DOUBLE_PRECISION, nullable=False)
    usd_per_eur = Column(Float, nullable=False)  # taux à l'achat
    unit_cost_eur = Column(DOUBLE_PRECISION, nullable=False)  # ou valeur au 31/12/2025 si step-up
    historical_unit_cost_eur = Column(DOUBLE_PRECISION, nullable=True)
    stepped_up = Column(Boolean, nullable=False, default=False)


class TaxLotDisposal(Base):
    """Quel lot une vente a consommé, et la plus-value réalisée (piste d'audit)."""
    __tablename__ = "tax_lot_disposals"
    __table_args__ = (
        UniqueConstraint("sell_trade_id", "lot_id", name="uq_tax_disposals_sell_lot"),
        Index("ix_tax_disposals_user_year", "user_id", "tax_year"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    sell_trade_id = Column(Integer, ForeignKey("trades.id"), nullable=False)
    lot_id = Column(Integer, ForeignKey("tax_lots.id"), nullable=False)
    asset_id = Column(Integer, ForeignKey("assets.id"), nullable=False)
    tax_year = Column(Integer, nullable=False)
    qty = Column(DOUBLE_PRECISION, nullable=False)
    proceeds_eur_cents = Column(Integer, nullable=False)
    cost_eur_cents = Column(Integer, nullable=False)
    gain_eur_cents = Column(Integer, nullable=False)
    taxed = Column(Boolean, nullable=False, default=False)  # régime du profil au moment de la vente


class TaxYear(Base):
    """Compteurs annuels (cache reconstructible avec recompute_tax_year)."""
    __tablename__ = "tax_years"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "year"),
    )

    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    year = Column(Integer, nullable=False)

    # Plus-values (régime général 10 %)
    cgt_gains_eur_cents = Column(Integer, nullable=False, default=0)
    cgt_losses_eur_cents = Column(Integer, nullable=False, default=0)
    exemption_base_eur_cents = Column(Integer, nullable=False, default=0)
    compl_available_eur_cents = Column(Integer, nullable=False, default=0)
    compl_cap_eur_cents = Column(Integer, nullable=False, default=0)
    cgt_due_eur_cents = Column(Integer, nullable=False, default=0)
    cgt_booked_eur_cents = Column(Integer, nullable=False, default=0)
    compl_used_eur_cents = Column(Integer, nullable=False, default=0)
    compl_created_eur_cents = Column(Integer, nullable=False, default=0)

    # TOB
    tob_owed_eur_cents = Column(Integer, nullable=False, default=0)

    # Dividendes
    div_gross_eur_cents = Column(Integer, nullable=False, default=0)
    div_wht_foreign_eur_cents = Column(Integer, nullable=False, default=0)
    div_exempt_base_eur_cents = Column(Integer, nullable=False, default=0)
    div_exempt_used_eur_cents = Column(Integer, nullable=False, default=0)
    div_pm_booked_eur_cents = Column(Integer, nullable=False, default=0)

    closed = Column(Boolean, nullable=False, default=False)


class TaxGuard(Base):
    """Table à une seule ligne : seul delete_profile met allow_delete à 1 (le temps de sa transaction)."""
    __tablename__ = "tax_guard"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_tax_guard_single_row"),
    )

    id = Column(Integer, primary_key=True)
    allow_delete = Column(Integer, nullable=False, default=0)


# Triggers + ligne du garde-fou : créés aussi par create_all (base de test en mémoire).
# En production c'est la migration 0003 qui les crée (Alembic ne les voit pas).
event.listen(TaxGuard.__table__, "after_create", DDL("INSERT INTO tax_guard (id, allow_delete) VALUES (1, 0)"))
event.listen(TaxEvent.__table__, "after_create", DDL(
    "CREATE TRIGGER tax_events_no_update BEFORE UPDATE ON tax_events "
    "BEGIN SELECT RAISE(ABORT, 'tax_events is append-only'); END"
))
event.listen(TaxEvent.__table__, "after_create", DDL(
    "CREATE TRIGGER tax_events_no_delete BEFORE DELETE ON tax_events "
    "WHEN (SELECT allow_delete FROM tax_guard) = 0 "
    "BEGIN SELECT RAISE(ABORT, 'tax_events is append-only'); END"
))
