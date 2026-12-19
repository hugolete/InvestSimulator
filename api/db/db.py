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

    ⚠️ Conséquence : une transaction démarre dès la première LECTURE. Deux transactions qui lisent
    puis écrivent en même temps ne s'attendent plus : SQLite fait échouer la seconde tout de suite
    ("database is locked"), car l'attendre créerait un interblocage. Tout chemin qui lit puis écrit
    doit donc commencer par begin_immediate(db).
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


def begin_immediate(db) -> None:
    """Ouvre une transaction BEGIN IMMEDIATE : le verrou d'écriture est pris avant la première lecture.

    Un autre écrivain attend alors son tour (timeout de 10 s) au lieu d'échouer. Une transaction
    déjà ouverte (lectures de la route) est d'abord terminée : BEGIN IMMEDIATE n'est possible
    qu'en début de transaction. Les objets déjà chargés sont relus à leur prochain accès.
    """
    if db.in_transaction():
        db.commit()

    db.connection(execution_options={"immediate": True})

# Fonction helper pour FastAPI
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
