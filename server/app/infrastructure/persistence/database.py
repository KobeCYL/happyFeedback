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


# 需要补齐的列：表名 → {列名: (MySQL DDL, SQLite DDL)}。全新库由 create_all 覆盖，这里兜旧库。
_SCHEMA_COLUMNS = {
    "widget_project": {
        "capture_level": ("VARCHAR(16) NULL DEFAULT 'user'", "TEXT NULL DEFAULT 'user'"),
    },
    "widget_feedback": {
        "reporter_role": ("VARCHAR(16) NULL DEFAULT 'user'", "TEXT NULL DEFAULT 'user'"),
        "picked_element": ("JSON NULL", "TEXT NULL"),
        "picked_elements": ("JSON NULL", "TEXT NULL"),
        "fix_report": ("JSON NULL", "TEXT NULL"),
        "ai_acceptance": ("VARCHAR(16) NULL DEFAULT 'pending'", "TEXT NULL DEFAULT 'pending'"),
        "dev_acceptance": ("VARCHAR(16) NULL DEFAULT 'pending'", "TEXT NULL DEFAULT 'pending'"),
        "qa_acceptance": ("VARCHAR(16) NULL DEFAULT 'pending'", "TEXT NULL DEFAULT 'pending'"),
        "capture_level": ("VARCHAR(16) NULL DEFAULT 'user'", "TEXT NULL DEFAULT 'user'"),
        "sdk_version": ("VARCHAR(16) NULL", "TEXT NULL"),
        "recording_path": ("VARCHAR(255) NULL", "TEXT NULL"),
        "recording_bytes": ("INT NULL", "INTEGER NULL"),
        "recording_duration_ms": ("INT NULL", "INTEGER NULL"),
        "recording_event_count": ("INT NULL", "INTEGER NULL"),
        "recording_version": ("VARCHAR(8) NULL", "TEXT NULL"),
        "fixed_at": ("DATETIME NULL", "DATETIME NULL"),
        "accepted_at": ("DATETIME NULL", "DATETIME NULL"),
    },
}

# 补列后需补建的索引（仅旧库触达；新库 create_all 一次建齐）
_SCHEMA_INDEXES = {
    "widget_feedback": {
        "ai_acceptance": "idx_widget_fb_ai_acc",
        "dev_acceptance": "idx_widget_fb_dev_acc",
        "qa_acceptance": "idx_widget_fb_qa_acc",
    },
}

# 旧反馈状态 → 新状态（一次性幂等迁移；wontfix/spam 语义不变不动）
_STATUS_MIGRATION = {
    "pending": "pending_fix",
    "triaged": "fixing",
    "resolved": "fixed",
}


def _existing_columns(conn, table: str) -> set:
    if IS_MYSQL:
        return {row[0] for row in conn.execute(text(f"SHOW COLUMNS FROM {table}"))}
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


def _ensure_schema() -> None:
    """兼容已有库（复用旧数据卷时）：按 _SCHEMA_COLUMNS 通用补列（双引擎），补验收索引。
    幂等：列已存在则跳过。失败记录日志不中断启动（新库不依赖本函数）。"""
    from loguru import logger

    for table, columns in _SCHEMA_COLUMNS.items():
        try:
            with engine.begin() as conn:
                existing = _existing_columns(conn, table)
                if not existing:
                    continue  # 表不存在 → create_all 已建/将建
                for col, (mysql_ddl, sqlite_ddl) in columns.items():
                    if col in existing:
                        continue
                    ddl = mysql_ddl if IS_MYSQL else sqlite_ddl
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))
                    logger.info(f"[schema] {table}.{col} 补列完成")
                if IS_MYSQL:
                    shown = {row[2] for row in conn.execute(text(f"SHOW INDEX FROM {table}"))}
                    for col, idx_name in _SCHEMA_INDEXES.get(table, {}).items():
                        if idx_name not in shown:  # 列已确保存在（旧有或上面刚补）
                            conn.execute(text(f"CREATE INDEX {idx_name} ON {table} ({col})"))
                            logger.info(f"[schema] {table} 索引 {idx_name} 创建完成")
                else:
                    for col, idx_name in _SCHEMA_INDEXES.get(table, {}).items():
                        conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table} ({col})"))
        except Exception as exc:
            logger.warning(f"[schema] {table} 补列跳过：{exc}")  # 表不存在等可恢复场景


def _upgrade_column_types() -> None:
    """列类型升级（MySQL only）：screenshot TEXT(64KB) → MEDIUMTEXT(16MB)。
    历史根因：整页截图 base64 >64KB 时写入报 Data too long → 提交 500。"""
    if not IS_MYSQL:
        return
    try:
        with engine.begin() as conn:
            row = conn.execute(text(
                "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'widget_feedback' AND COLUMN_NAME = 'screenshot'"
            )).first()
            if row and str(row[0]).lower() == "text":
                conn.execute(text("ALTER TABLE widget_feedback MODIFY COLUMN screenshot MEDIUMTEXT NULL COMMENT '提交瞬间页面截图(dataURL jpeg)'"))
                from loguru import logger
                logger.info("[schema] widget_feedback.screenshot 升级为 MEDIUMTEXT")
    except Exception as exc:
        from loguru import logger
        logger.warning(f"[schema] screenshot 列升级跳过：{exc}")


def _migrate_status_values() -> None:
    """旧状态一次性迁移到闭环状态机。幂等：迁移完成后 WHERE 命中 0 行。"""
    from loguru import logger

    try:
        with engine.begin() as conn:
            for old, new in _STATUS_MIGRATION.items():
                res = conn.execute(
                    text(f"UPDATE widget_feedback SET status = :new WHERE status = :old"),
                    {"new": new, "old": old},
                )
                if res.rowcount:
                    logger.info(f"[migrate] status {old} → {new}: {res.rowcount} 行")
    except Exception as exc:
        logger.warning(f"[migrate] 状态迁移跳过：{exc}")


def init_database():
    """建表（含全部索引）→ 旧库补列 → 旧状态迁移。SQLite 首次运行自动建库文件。"""
    from app.infrastructure.persistence import models  # noqa: F401 注册表

    if DATABASE_URL.startswith("sqlite"):
        os.makedirs(os.path.dirname(DATABASE_URL.replace("sqlite:///", "")) or ".", exist_ok=True)
    Base.metadata.create_all(engine)
    _ensure_schema()
    _upgrade_column_types()
    _migrate_status_values()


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
