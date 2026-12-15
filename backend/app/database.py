"""数据库连接与会话管理。"""
from __future__ import annotations

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
    pool_pre_ping=True,
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _record):  # pragma: no cover - 基础设施
    if DATABASE_URL.startswith("sqlite"):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _sqlite_add_missing_columns() -> None:
    """轻量迁移：给已存在的表补上新增的可空列。

    只用 SQLite（项目默认库）。create_all 不会修改已存在的表结构，
    所以新增字段必须在这里显式 ALTER，否则老库一用就报 no such column。
    """
    if not DATABASE_URL.startswith("sqlite"):
        return
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    wanted: dict[str, dict[str, str]] = {}
    with engine.begin() as conn:
        existing_tables = set(insp.get_table_names())
        for table, cols in wanted.items():
            if table not in existing_tables:
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for col, ddl in cols.items():
                if col in have:
                    continue
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))


def init_db() -> None:
    from . import models  # noqa: F401  确保模型被注册

    Base.metadata.create_all(bind=engine)
    try:
        _sqlite_add_missing_columns()
    except Exception:  # pragma: no cover - 迁移失败不阻塞启动
        pass
