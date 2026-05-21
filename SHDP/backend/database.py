from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from config import settings
import logging

logger = logging.getLogger(__name__)

engine = None
SessionLocal = None


class Base(DeclarativeBase):
    pass


def _create_table_safe(table, eng):
    """Create a single table, skipping if it already exists or on any error."""
    try:
        insp = inspect(eng)
        if insp.has_table(table.name):
            logger.info(f"Table '{table.name}' already exists — skipping.")
            return
        table.create(bind=eng, checkfirst=True)
        logger.info(f"Table '{table.name}' created.")
    except Exception as e:
        logger.warning(f"Could not create table '{table.name}': {e}")


def _add_column_safe(eng, table_name: str, column_name: str, column_def: str):
    """Add a column to an existing table if it doesn't already exist."""
    try:
        insp = inspect(eng)
        if not insp.has_table(table_name):
            return
        existing = [c["name"].lower() for c in insp.get_columns(table_name)]
        if column_name.lower() in existing:
            return
        with eng.connect() as conn:
            conn.execute(
                __import__("sqlalchemy").text(
                    f"ALTER TABLE [{table_name}] ADD [{column_name}] {column_def}"
                )
            )
            conn.commit()
        logger.info(f"Migration: added column '{column_name}' to '{table_name}'.")
    except Exception as exc:
        logger.warning(f"Migration: could not add '{column_name}' to '{table_name}': {exc}")


def _run_migrations(eng):
    """Apply incremental schema migrations for columns added after initial deployment."""
    _add_column_safe(eng, "shdp_incidents", "chat_negotiated", "BIT NULL DEFAULT 0")


def init_db():
    global engine, SessionLocal
    if not settings.AZURE_SQL_CONN:
        logger.warning("AZURE_SQL_CONN not set — running without database (degraded mode)")
        return
    try:
        engine = create_engine(
            settings.AZURE_SQL_CONN,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=5,
            max_overflow=10,
            pool_timeout=30,
            connect_args={
                "timeout": 30,
                "connect_timeout": 30,
            },
        )
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

        from models import Base as ModelBase
        # Create each table individually so one failure doesn't block the others
        for table in ModelBase.metadata.sorted_tables:
            _create_table_safe(table, engine)

        # Apply incremental column migrations (idempotent — safe to run every startup)
        _run_migrations(engine)

        logger.info("Database initialised.")
    except Exception as e:
        logger.error(f"Database engine init failed: {e} — running in degraded mode")


def get_db():
    if SessionLocal is None:
        raise RuntimeError("Database not initialised (degraded mode)")
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
