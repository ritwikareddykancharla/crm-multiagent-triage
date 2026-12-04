"""SQLAlchemy 2.0 database engine & session factory with PostgreSQL and SQLite fallback."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.crm_db.models import Base


class DatabaseManager:
    """Manages SQLAlchemy engine lifecycle and transactional sessions."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.engine: Engine = self._build_engine(database_url)
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    @staticmethod
    def _build_engine(database_url: str) -> Engine:
        is_sqlite = database_url.startswith("sqlite")
        if is_sqlite:
            connect_args = {"check_same_thread": False}
            if ":memory:" in database_url:
                return create_engine(
                    database_url,
                    connect_args=connect_args,
                    poolclass=StaticPool,
                )
            return create_engine(database_url, connect_args=connect_args)

        return create_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )

    def init_schema(self) -> None:
        """Create all tables if they do not exist."""
        Base.metadata.create_all(bind=self.engine)

    def drop_all(self) -> None:
        """Drop all tables (used in isolated tests and benchmark resets)."""
        Base.metadata.drop_all(bind=self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Yield a transactional SQLAlchemy session."""
        db = self._session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def healthcheck(self) -> bool:
        """Verify database connectivity."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False


def create_database_manager(database_url: str = "sqlite:///:memory:") -> DatabaseManager:
    """Create a DatabaseManager with automatic fallback to SQLite if Postgres is unreachable."""
    manager = DatabaseManager(database_url)
    if not database_url.startswith("sqlite") and not manager.healthcheck():
        manager = DatabaseManager("sqlite:///./crm_triage_fallback.db")
    manager.init_schema()
    return manager
