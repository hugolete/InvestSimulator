import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from pathlib import Path


db_path = Path(__file__).parent / "invest_simulator.db"

# DATABASE_URL permet de pointer vers une autre base (ex : "sqlite://" en mémoire pour les tests).
# Par défaut : le fichier invest_simulator.db à côté de ce module.
SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{db_path}"

# timeout : attente (secondes) d'un verrou d'écriture SQLite avant "database is locked" (5 s par défaut)
engine_kwargs = {"connect_args": {"check_same_thread": False, "timeout": 10}}

if SQLALCHEMY_DATABASE_URL in ("sqlite://", "sqlite:///:memory:"):
    # Une seule connexion partagée, sinon chaque session verrait une base en mémoire vide
    engine_kwargs["poolclass"] = StaticPool
else:
    engine_kwargs["pool_recycle"] = 1800

def configure_sqlite_transactions(target_engine) -> None:
    """Recette pysqlite de SQLAlchemy : c'est SQLAlchemy qui émet BEGIN, pas le driver.

    Sans ça, le driver sqlite3 ouvre ses transactions lui-même, paresseusement, avant la première
    écriture : impossible d'obtenir un BEGIN IMMEDIATE. Pour une transaction immédiate (verrou
    d'écriture pris avant toute lecture), ouvrir la connexion avec
    `db.connection(execution_options={"immediate": True})` avant la première requête.
    Le comportement de toutes les autres requêtes reste celui d'un BEGIN classique.
    """
    @event.listens_for(target_engine, "connect")
    def _on_connect(dbapi_connection, connection_record):
        dbapi_connection.isolation_level = None

    @event.listens_for(target_engine, "begin")
    def _on_begin(conn):
        if conn.get_execution_options().get("immediate"):
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.exec_driver_sql("BEGIN")


engine = create_engine(SQLALCHEMY_DATABASE_URL, **engine_kwargs)

if engine.dialect.name == "sqlite":
    configure_sqlite_transactions(engine)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Fonction helper pour FastAPI
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
