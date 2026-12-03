"""
HappyFeedback 宿主后端钩子（FastAPI/Starlette 通用版）
======================================================

把"背后的日志/接口行为/缓存"按 X-FB-Trace 关联给反馈系统：
  ① 请求行（方法/路径/状态码/耗时）
  ② 该请求处理期间的应用日志（logging，≥设定级别）
  ③ 可选缓存快照（cache_snapshot=callable）
上报到 /api/v1/widget/public/host-diagnostics，反馈详情「🖥 后端」Tab 按时间线对齐展示。

接入（三行）：
    from integrations.fastapi.happyfeedback_trace import install_feedback_trace
    hook = install_feedback_trace(app,
        base_url="https://t.widget.new123.vip:8443",   # HappyFeedback 地址
        project_key="offerkiller",                      # 你的 projectKey
        project_secret="whsec_xxx",                     # 项目验签密钥（后台项目管理里）
    )

隐私：不记录请求/响应体（只有行级元数据）；日志在 Feedback 服务端二次脱敏（password/token 等 ***）；
    无 trace 头的请求零开销旁路；上报异步尽力而为，绝不影响宿主响应。
"""

import contextvars
import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import httpx
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

logger = logging.getLogger("happyfeedback.trace")

_FLUSH_THRESHOLD = 40
_FLUSH_INTERVAL = 5.0
_MAX_ROWS_PER_POST = 2000
_MAX_MSG = 4000

_trace_state: contextvars.ContextVar[Optional["_TraceState"]] = contextvars.ContextVar("fb_trace_state", default=None)


class _TraceState:
    __slots__ = ("trace_id", "rows")

    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id
        self.rows: List[Dict[str, Any]] = []

    def add(self, kind: str, level: Optional[str], source: Optional[str], message: str,
            data: Optional[dict], ts: Optional[datetime] = None) -> None:
        if len(self.rows) >= _MAX_ROWS_PER_POST:
            return
        self.rows.append({
            "kind": kind,
            "level": (level or "").upper()[:16] or None,
            "source": (source or "")[:255] or None,
            "message": str(message)[:_MAX_MSG],
            "data": data if isinstance(data, dict) else None,
            "ts": (ts or datetime.now()).isoformat(timespec="seconds"),
        })


class FeedbackTraceHook:
    def __init__(self, base_url: str, project_key: str, project_secret: str,
                 cache_snapshot: Optional[Callable[[str], dict]] = None,
                 log_level: int = logging.INFO, service_name: str = "host-backend") -> None:
        self.base_url = base_url.rstrip("/")
        self.project_key = project_key
        self.project_secret = project_secret
        self.cache_snapshot = cache_snapshot
        self.service_name = service_name
        self.pending: List[Dict[str, Any]] = []
        self.pending_lock = threading.Lock()
        self._stop = threading.Event()
        self._log_handler = _TraceLogHandler(self, level=log_level)
        logging.getLogger().addHandler(self._log_handler)
        self._timer = threading.Thread(target=self._flush_loop, daemon=True, name="fb-trace-flush")
        self._timer.start()

    # ---- 日志 handler / 中间件调用 ----
    def add_row(self, trace_id: str, kind: str, level: Optional[str], source: Optional[str],
                message: str, data: Optional[dict] = None) -> None:
        row: Dict[str, Any] = {
            "kind": kind, "level": (level or "").upper()[:16] or None,
            "source": source or self.service_name,
            "message": str(message)[:_MAX_MSG],
            "data": {"traceId": trace_id, **(data or {})},
            "ts": datetime.now().isoformat(timespec="seconds"),
        }
        with self.pending_lock:
            self.pending.append(row)
        if len(self.pending) >= _FLUSH_THRESHOLD:
            self.flush()

    def finish_request(self, st: _TraceState, method: str, path: str, status: int, ms: int) -> None:
        st.rows.append({
            "kind": "log", "level": "INFO", "source": self.service_name,
            "message": f"{method} {path} -> {status} ({ms}ms)",
            "data": {"traceId": st.trace_id, "type": "http", "method": method,
                     "path": path, "status": status, "durationMs": ms},
            "ts": datetime.now().isoformat(timespec="seconds"),
        })
        if self.cache_snapshot:
            try:
                snap = self.cache_snapshot(st.trace_id)
                if snap:
                    st.rows.append({"kind": "cache", "level": None, "source": self.service_name,
                                    "message": "cache snapshot", "data": {"traceId": st.trace_id, **snap},
                                    "ts": datetime.now().isoformat(timespec="seconds")})
            except Exception as exc:
                logger.debug("cache snapshot failed: %s", exc)
        self._enqueue(st.rows)

    def _enqueue(self, rows: List[Dict[str, Any]]) -> None:
        with self.pending_lock:
            self.pending.extend(rows)
        if len(self.pending) >= _FLUSH_THRESHOLD:
            self.flush()

    def _flush_loop(self) -> None:
        while not self._stop.wait(_FLUSH_INTERVAL):
            try:
                self.flush()
            except Exception as exc:
                logger.debug("flush error: %s", exc)

    def flush(self) -> None:
        with self.pending_lock:
            rows, self.pending = self.pending[:_MAX_ROWS_PER_POST], self.pending[_MAX_ROWS_PER_POST:]
        if not rows:
            return
        trace_id = ""
        for r in rows:
            tid = (r.get("data") or {}).get("traceId")
            if tid:
                trace_id = tid
                break
        try:
            httpx.post(
                f"{self.base_url}/api/v1/widget/public/host-diagnostics",
                json={"projectKey": self.project_key, "traceId": trace_id, "rows": rows},
                headers={"X-Widget-Project-Secret": self.project_secret},
                timeout=8,
            )
        except Exception as exc:
            logger.debug("host-diagnostics post failed: %s", exc)

    def shutdown(self) -> None:
        self._stop.set()
        logging.getLogger().removeHandler(self._log_handler)


class _TraceLogHandler(logging.Handler):
    def __init__(self, hook: FeedbackTraceHook, level: int = logging.INFO) -> None:
        super().__init__(level=level)
        self._hook = hook

    def emit(self, record: logging.LogRecord) -> None:
        try:
            st = _trace_state.get()
            if not st:
                return
            self._hook.add_row(st.trace_id, "log", record.levelname, record.name, self.format(record))
        except Exception:
            pass


class FeedbackTraceMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, hook: FeedbackTraceHook) -> None:
        super().__init__(app)
        self._hook = hook

    async def dispatch(self, request: Request, call_next: Callable[..., Any]) -> Any:
        trace_id = request.headers.get("x-fb-trace", "")
        if not trace_id or request.url.path.startswith("/widget/"):
            return await call_next(request)  # 无 trace / 反馈系统自身流量：零开销旁路
        st = _TraceState(trace_id[:64])
        token = _trace_state.set(st)
        started = time.time()
        try:
            response = await call_next(request)
            self._hook.finish_request(st, request.method, request.url.path,
                                      response.status_code, int((time.time() - started) * 1000))
            return response
        finally:
            _trace_state.reset(token)


def install_feedback_trace(
    app: Any,
    base_url: str,
    project_key: str,
    project_secret: str,
    cache_snapshot: Optional[Callable[[str], dict]] = None,
    log_level: int = logging.INFO,
    service_name: str = "host-backend",
) -> FeedbackTraceHook:
    """在 FastAPI/Starlette 应用安装：中间件 + 根 logger handler + 定时批量上报。返回 hook 便于测试/关闭。"""
    hook = FeedbackTraceHook(base_url, project_key, project_secret,
                             cache_snapshot=cache_snapshot, log_level=log_level, service_name=service_name)
    app.add_middleware(FeedbackTraceMiddleware, hook=hook)
    return hook
