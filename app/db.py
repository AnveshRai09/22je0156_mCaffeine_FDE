"""Database engine and session.

DATABASE_URL comes from the environment (Neon Postgres in production).
"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


def _normalise(url: str) -> str:
    # Neon gives postgresql://...; SQLAlchemy needs the psycopg v3 driver name.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _normalise(os.getenv("DATABASE_URL", ""))

engine = (
    create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=5, max_overflow=5)
    if DATABASE_URL.startswith("postgresql")
    else create_engine(DATABASE_URL, pool_pre_ping=True)
    if DATABASE_URL
    else None
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False) if engine else None


class Base(DeclarativeBase):
    pass


def get_db():
    if SessionLocal is None:
        raise RuntimeError("DATABASE_URL is not configured")
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
