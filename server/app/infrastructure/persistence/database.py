"""数据库层（独立项目自包含版）—— MySQL / SQLite 均可。

DATABASE_URL 环境变量：
  MySQL（推荐，支持 GET_LOCK 并发串行化）:
    mysql+pymysql://root:123456@db:3306/feedback_widget?charset=utf8mb4
  SQLite（本地快速试用；并发发放积分退化为串行写，功能不受影响）:
    sqlite:///./data/feedback_widget.db
"""

import os
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm import declarative_base
from loguru import logger

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "sqlite:///./data/feedback_widget.db",
)
IS_MYSQL = DATABASE_URL.startswith("mysql")

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args=_connect_args,
    **({"pool_size": 10, "max_overflow": 20} if IS_MYSQL else {}),
)

Base = declarative_base()

SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session():
    """FastAPI 依赖：请求级 Session"""
    db = SessionFactory()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope():
    s = SessionFactory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def _ensure_legacy_columns():
    """兼容已有库（复用旧数据卷时）：为 widget_feedback 补齐新增列。全新库由 create_all 覆盖。"""
    if not IS_MYSQL:
        return
    try:
        with engine.begin() as conn:
            existing = {row[0] for row in conn.execute(text("SHOW COLUMNS FROM widget_feedback"))}
            if "reporter_role" not in existing:
                conn.execute(text("ALTER TABLE widget_feedback ADD COLUMN reporter_role VARCHAR(16) NULL DEFAULT 'user' COMMENT '反馈者角色: user/pm/tester'"))
                conn.execute(text("CREATE INDEX idx_widget_feedback_role ON widget_feedback (reporter_role)"))
            if "picked_element" not in existing:
                conn.execute(text("ALTER TABLE widget_feedback ADD COLUMN picked_element JSON NULL COMMENT '圈选目标元素'"))
            if "picked_elements" not in existing:
                conn.execute(text("ALTER TABLE widget_feedback ADD COLUMN picked_elements JSON NULL COMMENT '圈选元素数组(≤5)'"))
    except Exception:
        pass  # 表不存在时 create_all 会建


def init_database():
    """建表（含全部索引）。SQLite 首次运行自动建库文件。"""
    from app.infrastructure.persistence import models  # noqa: F401 注册表

    if DATABASE_URL.startswith("sqlite"):
        os.makedirs(os.path.dirname(DATABASE_URL.replace("sqlite:///", "")) or ".", exist_ok=True)
    Base.metadata.create_all(engine)
    _ensure_legacy_columns()


def acquire_user_lock(conn, key: str, timeout: int = 10) -> bool:
    """用户级串行化锁：MySQL 用 GET_LOCK；非 MySQL（SQLite 单写者）直接放行。"""
    if not IS_MYSQL:
        return True
    got = conn.execute(text("SELECT GET_LOCK(:k, :t)"), {"k": key, "t": timeout}).scalar()
    return got == 1


def release_user_lock(conn, key: str) -> None:
    if not IS_MYSQL:
        return
    try:
        conn.execute(text("SELECT RELEASE_LOCK(:k)"), {"k": key})
    except Exception:
        pass
