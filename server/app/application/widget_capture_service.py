"""重度采集服务——会话录制落盘 / 浏览器诊断入库 / 宿主后端诊断入库（测试级专用）

- 录制：gzip(或明文) rrweb JSON → 解压校验 → data/recordings/<project_id>/<feedback_id>.json.gz
  并回填 widget_feedback.recording_* 元数据
- 浏览器诊断：network/console/storage 白名单清洗 → widget_feedback_diagnostics（feedback_id 唯一）
- 宿主诊断：宿主系统装钩子后按 X-FB-Trace 上报 → widget_host_diagnostic（≤2000 条/请求）
隐私：请求/响应体与存储值过 redact；password/token/secret 类键值一律 ***（清洗在控制器前完成）。
"""

import gzip as _gzip
import io as _io
import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.application.widget_feedback_service import WidgetError, redact_text
from app.infrastructure.persistence.models import (
    WidgetFeedbackDiagnosticsModel,
    WidgetFeedbackModel,
    WidgetHostDiagnosticModel,
)
from app.shared.utils import generate_id

RECORDING_DIR = os.environ.get("WIDGET_RECORDING_DIR", "data/recordings")
MAX_RECORDING_BYTES = 3 * 1024 * 1024   # 解压前上限
MAX_DIAG_PAYLOAD_BYTES = 200 * 1024     # 诊断 JSON 上限
MAX_HOST_ROWS = 2000                    # 宿主诊断单请求条数上限

_NET_LIMITS = {"url": 300, "reqSnippet": 800, "respSnippet": 800}
_NET_MAX_ROWS = 80
_CONSOLE_MAX_ROWS = 60
_CONSOLE_MSG = 600
_STORAGE_VAL = 120
_STORAGE_MAX_KEYS = 40
_SENSITIVE_KEY_RE = None  # 惰性编译


def _sensitive_key(key: str) -> bool:
    global _SENSITIVE_KEY_RE
    if _SENSITIVE_KEY_RE is None:
        import re
        _SENSITIVE_KEY_RE = re.compile(
            r"(passwo?rd|passwd|pwd|token|secret|authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id)",
            re.IGNORECASE)
    return bool(_SENSITIVE_KEY_RE.search(key or ""))


def _get_own_feedback(session: Session, project_id: str, feedback_id: str,
                      session_id: Optional[str], fingerprint: Optional[str]) -> WidgetFeedbackModel:
    """归属校验：反馈必须属于该项目，且 session 或 fingerprint 能对上（防遍历 attachment）。"""
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb or fb.project_id != project_id:
        raise WidgetError(404, "Feedback not found")
    fb_session = fb.session_id or ""
    fb_fp = fb.fingerprint or ""
    if session_id and fb_session and session_id == fb_session:
        return fb
    if fingerprint and fb_fp and fingerprint == fb_fp:
        return fb
    raise WidgetError(403, "attachment 会话校验失败")


def save_recording(
    session: Session,
    project_id: str,
    feedback_id: str,
    session_id: Optional[str],
    fingerprint: Optional[str],
    data: bytes,
    encoding: str,
    duration_ms: int,
    event_count: int,
) -> WidgetFeedbackModel:
    """录制落盘 + 元数据回填。同一反馈重复上传覆盖（以最后一次为准）。"""
    fb = _get_own_feedback(session, project_id, feedback_id, session_id, fingerprint)
    if len(data) > MAX_RECORDING_BYTES:
        raise WidgetError(413, "录制体积超限(>3MB)")
    import logging as _lg
    _lg.getLogger("app").info(f"[upload-diag] fb.session={fb.session_id} fb.fp={fb.fingerprint} recv.session={session_id} recv.fp={fingerprint}")
    if encoding == "gzip":
        try:
            plain = _gzip.decompress(data)
        except OSError:
            raise WidgetError(422, "gzip 数据解压失败")
    elif encoding == "plain":
        plain = data
    else:
        raise WidgetError(422, f"X-FB-Encoding 需 gzip/plain，收到 {encoding}")
    if len(plain) > MAX_RECORDING_BYTES:
        raise WidgetError(413, "录制体积超限(>3MB)")
    try:
        payload = json.loads(plain.decode("utf-8"))
        segments = payload.get("segments")
        if not isinstance(segments, list) or not segments:
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        raise WidgetError(422, "录制结构非法（需 {segments:[{startMs,events:[…]}]}）")
    rec_version = str(payload.get("version") or 1)[:8]

    dir_path = os.path.join(RECORDING_DIR, project_id)
    os.makedirs(dir_path, exist_ok=True)
    rel_path = os.path.join(RECORDING_DIR, project_id, f"{feedback_id}.rrweb.json.gz").replace("\\", "/")
    with open(rel_path, "wb") as f:
        f.write(_gzip.compress(plain))

    fb.recording_path = rel_path
    fb.recording_bytes = len(data)
    fb.recording_duration_ms = max(0, min(int(duration_ms or 0), 24 * 3600 * 1000))
    fb.recording_event_count = max(0, min(int(event_count or 0), 1_000_000))
    fb.recording_version = rec_version
    session.commit()
    return fb


def _clean_net(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for r in rows[:_NET_MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        item = {
            "method": str(r.get("method") or "GET")[:8],
            "url": str(r.get("url") or "")[:_NET_LIMITS["url"]],
            "status": int(r.get("status") or 0),
            "durationMs": int(r.get("durationMs") or 0),
        }
        for k, lim in (("reqSnippet", _NET_LIMITS["reqSnippet"]), ("respSnippet", _NET_LIMITS["respSnippet"])):
            v = r.get(k)
            if isinstance(v, str) and v.strip():
                item[k] = redact_text(v)[:lim]
        out.append(item)
    return out


def _clean_console(rows: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for r in rows[:_CONSOLE_MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        msg = r.get("message")
        if isinstance(msg, str) and msg.strip():
            out.append({
                "level": str(r.get("level") or "error")[:8],
                "message": redact_text(msg)[:_CONSOLE_MSG],
            })
    return out


def _clean_store(store: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not isinstance(store, dict):
        return out
    for k, v in list(store.items())[:_STORAGE_MAX_KEYS]:
        if not isinstance(k, str):
            continue
        if _sensitive_key(k):
            out[k[:64]] = "***"
        elif isinstance(v, str):
            out[k[:64]] = v[:_STORAGE_VAL]
    return out


def sanitize_diagnostics(payload: Any) -> Optional[Dict[str, Any]]:
    """浏览器诊断清洗：net/console/storage 白名单化 + 脱敏截断。空则 None。"""
    if not isinstance(payload, dict):
        return None
    cleaned: Dict[str, Any] = {}
    # 录制引擎自诊断（rrweb 加载/启动状态——排查"没有回放"的直接证据）
    rrweb_diag = payload.get("rrweb")
    if isinstance(rrweb_diag, dict):
        cleaned["rrweb"] = {
            "loaded": bool(rrweb_diag.get("loaded")),
            "started": bool(rrweb_diag.get("started")),
            "error": str(rrweb_diag.get("error") or "")[:120] or None,
            "segments": int(rrweb_diag.get("segments") or 0),
        }
    net = _clean_net(payload.get("net"))
    if net:
        cleaned["net"] = net
    console_rows = _clean_console(payload.get("console"))
    if console_rows:
        cleaned["console"] = console_rows
    storage_in = payload.get("storage")
    if isinstance(storage_in, dict):
        storage = {
            "local": _clean_store(storage_in.get("local")),
            "session": _clean_store(storage_in.get("session")),
            "cookie": _clean_store(storage_in.get("cookie")),
            "indexedDB": [str(n)[:64] for n in (storage_in.get("indexedDB") or [])[:20] if n],
        }
        if any([storage["local"], storage["session"], storage["cookie"], storage["indexedDB"]]):
            cleaned["storage"] = storage
    return cleaned or None


def save_diagnostics(
    session: Session,
    project_id: str,
    feedback_id: str,
    session_id: Optional[str],
    fingerprint: Optional[str],
    trace_id: Optional[str],
    payload: Any,
) -> WidgetFeedbackDiagnosticsModel:
    fb = _get_own_feedback(session, project_id, feedback_id, session_id, fingerprint)
    cleaned = sanitize_diagnostics(payload)
    if not cleaned:
        raise WidgetError(422, "诊断内容清洗后为空")
    row = session.query(WidgetFeedbackDiagnosticsModel).filter(
        WidgetFeedbackDiagnosticsModel.feedback_id == feedback_id).first()
    if row:
        row.payload = cleaned
        row.trace_id = (trace_id or "")[:64] or row.trace_id
    else:
        row = WidgetFeedbackDiagnosticsModel(
            id=generate_id(),
            project_id=project_id,
            feedback_id=feedback_id,
            trace_id=(trace_id or "")[:64] or None,
            payload=cleaned,
        )
        session.add(row)
    session.commit()
    return row


def save_host_diagnostics(
    session: Session,
    project_id: str,
    trace_id: str,
    rows: List[Dict[str, Any]],
) -> int:
    """宿主后端诊断批量入库。trace_id 必填；单请求 ≤2000 行。"""
    if not trace_id:
        raise WidgetError(422, "trace_id 必填")
    if not isinstance(rows, list) or not rows:
        raise WidgetError(422, "rows 必填")
    allowed = 0
    for r in rows[:MAX_HOST_ROWS]:
        if not isinstance(r, dict):
            continue
        kind = str(r.get("kind") or "").strip().lower()[:16]
        if kind not in ("log", "cache"):
            continue
        ts_raw = r.get("ts")
        try:
            ts = datetime.fromisoformat(str(ts_raw)) if ts_raw else datetime.now()
        except ValueError:
            ts = datetime.now()
        data = r.get("data")
        session.add(WidgetHostDiagnosticModel(
            id=generate_id(),
            project_id=project_id,
            trace_id=str(trace_id)[:64],
            kind=kind,
            level=str(r.get("level") or "")[:16] or None,
            source=str(r.get("source") or "")[:255] or None,
            message=redact_text(str(r.get("message") or ""))[:4000] or None,
            data=data if isinstance(data, dict) else None,
            ts=ts,
        ))
        allowed += 1
    session.commit()
    return allowed


def get_diagnostics(session: Session, feedback_id: str) -> Optional[Dict[str, Any]]:
    row = session.query(WidgetFeedbackDiagnosticsModel).filter(
        WidgetFeedbackDiagnosticsModel.feedback_id == feedback_id).first()
    return row.payload if row else None


def get_host_diagnostics(session: Session, project_id: str, trace_id: str,
                         limit: int = 200) -> List[Dict[str, Any]]:
    # cache 行量少且关键（保底全带）；日志行取最新尾部；合并按时间升序返回
    base = session.query(WidgetHostDiagnosticModel).filter(
        WidgetHostDiagnosticModel.project_id == project_id,
        WidgetHostDiagnosticModel.trace_id == trace_id,
    )
    cache_rows = base.filter(WidgetHostDiagnosticModel.kind == "cache").order_by(
        WidgetHostDiagnosticModel.ts.asc()).limit(50).all()
    log_rows = base.filter(WidgetHostDiagnosticModel.kind == "log").order_by(
        WidgetHostDiagnosticModel.ts.desc()).limit(max(1, min(limit, 500) - 50)).all()
    rows = sorted(cache_rows + log_rows, key=lambda r: (r.ts or datetime.min))
    return [
        {
            "kind": r.kind,
            "level": r.level,
            "source": r.source,
            "message": r.message,
            "data": r.data,
            "ts": r.ts.isoformat(timespec="seconds") if r.ts else None,
        }
        for r in rows
    ]
