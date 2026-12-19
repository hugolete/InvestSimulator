"""align legacy tables with the models

orders and user_positions were created by hand-written SQL on the VPS, not by create_all,
so they differ slightly from models.py:
- orders: id not declared NOT NULL, no ix_orders_id index;
- user_positions: no foreign keys.
SQLite can't add those to an existing table, so both tables are rebuilt (new table, rows copied,
old table dropped, new one renamed). On a database created from 0001 this rebuild is harmless:
same definition, same rows.

The table definitions are frozen here on purpose (not imported from models.py), so this migration
keeps doing exactly the same thing whatever the models become later.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _orders_table() -> sa.Table:
    return sa.Table(
        'orders', sa.MetaData(),
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('asset_id', sa.Integer(), nullable=False),
        sa.Column('order_type', sa.String(), nullable=False),
        sa.Column('target_percentage', sa.Float(), nullable=True),
        sa.Column('trigger_price', sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column('quantity', sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.Index('ix_orders_id', 'id'),
        sqlite_autoincrement=True,
    )


def _user_positions_table() -> sa.Table:
    return sa.Table(
        'user_positions', sa.MetaData(),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('asset_id', sa.Integer(), nullable=False),
        sa.Column('quantity', sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column('pmp', sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column('total_cost', sa.DOUBLE_PRECISION(), nullable=True),
        sa.Column('last_updated', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['asset_id'], ['assets.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('user_id', 'asset_id'),
    )


def _orders_sequence(bind) -> int | None:
    """Current AUTOINCREMENT counter of orders (highest id ever given), None if never used."""
    has_sequence_table = bind.execute(sa.text(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
    )).first()

    if not has_sequence_table:
        return None

    return bind.execute(sa.text("SELECT seq FROM sqlite_sequence WHERE name = 'orders'")).scalar()


def upgrade() -> None:
    bind = op.get_bind()

    # Rebuilding resets the AUTOINCREMENT counter to the highest id still present, so ids of
    # deleted orders would be given out again. Saved here, restored after the rebuild.
    orders_seq = _orders_sequence(bind)

    # recreate="always" + copy_from: rebuild from the definition above instead of the reflected one
    with op.batch_alter_table('orders', copy_from=_orders_table(), recreate='always'):
        pass

    with op.batch_alter_table('user_positions', copy_from=_user_positions_table(), recreate='always'):
        pass

    if orders_seq is not None:
        current = _orders_sequence(bind)

        if current is None:
            bind.execute(sa.text("INSERT INTO sqlite_sequence (name, seq) VALUES ('orders', :seq)"), {"seq": orders_seq})
        elif current < orders_seq:
            bind.execute(sa.text("UPDATE sqlite_sequence SET seq = :seq WHERE name = 'orders'"), {"seq": orders_seq})


def downgrade() -> None:
    # Nothing to undo in practice: the old shape only differed by missing constraints / index.
    pass
