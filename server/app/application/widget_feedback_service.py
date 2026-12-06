"""反馈插件 Widget 服务层 - 上报校验/轨迹清洗/规则分诊/积分发放/查询统计

独立模块约定：所有表使用 widget_ 前缀，与既有 feedback_record 等业务完全解耦；
将来抽出为独立开源服务时，本文件 + widget_* 控制器 + models.py 的 widget_ 表可整体迁移。
"""

import math
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.infrastructure.persistence.models import (
    WidgetBehaviorEventModel,
    WidgetFeedbackModel,
    WidgetPointLedgerModel,
    WidgetProjectModel,
    WidgetRewardEventModel,
)
from app.shared.utils import generate_id

# ---- 枚举与规则 ----

PROBLEM_TYPES = ("bug", "experience", "suggestion", "question", "other")

PROBLEM_TYPE_LABELS = {
    "bug": "Bug",
    "experience": "体验",
    "suggestion": "建议",
    "question": "咨询",
    "other": "其他",
}

# 类型 -> 默认优先级（bug 马上修，建议评估后做）
PRIORITY_BY_TYPE = {
    "bug": "P1",
    "experience": "P2",
    "suggestion": "P3",
    "question": "P4",
    "other": "P4",
}

PRIORITY_ORDER = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}

FEEDBACK_STATUSES = ("pending_fix", "fixing", "fixed", "accepted", "wontfix", "spam")
ACCEPTANCE_STATUSES = ("pending", "passed", "failed")
CAPTURE_LEVELS = ("user", "test")  # 顺序即严格度：env 上限按此裁剪项目级别

# 反馈者角色：实际用户 / 产品经理 / 测试人员
REPORTER_ROLES = ("user", "pm", "tester")

# 轨迹事件允许的字段（服务端二次清洗，杜绝客户端误传的敏感值）
_TRAJECTORY_EVENT_FIELDS = {
    "pageview": ("seq", "t", "type", "url", "title"),
    "click": ("seq", "t", "type", "target", "selector", "x", "y", "pageUrl"),
    "api": ("seq", "t", "type", "method", "url", "status", "durationMs", "respSnippet"),
    "js_error": ("seq", "t", "type", "message", "source"),
    "console_error": ("seq", "t", "type", "message", "stack"),
}

MAX_EVENTS = 60
MAX_TRAJECTORY_BYTES = 32 * 1024
MAX_SNIPPETS = 5
SNIPPET_MAX_LEN = 300

# 数值型字段：必须可转 int，否则整键丢弃（堵类型注入）
_NUMERIC_EVENT_KEYS = frozenset({"seq", "t", "status", "durationMs"})
# 点击坐标白名单：只接受 "12.3%" 形式（后台点击图直接拼进 style，格式必须收紧）
_PERCENT_RE = None  # 延迟编译，见 _valid_percent()

def _valid_percent(val) -> bool:
    global _PERCENT_RE
    if _PERCENT_RE is None:
        import re as _re
        _PERCENT_RE = _re.compile(r"^\d{1,3}(\.\d{1,2})?%$")
    return isinstance(val, str) and bool(_PERCENT_RE.match(val))

_RATE_LIMIT_FINGERPRINT_KEY = "widget.rate_limit_per_day"
_RATE_LIMIT_IP_KEY = "widget.ip_rate_limit_per_day"
_HOT_THRESHOLD_KEY = "widget.hot_threshold"
_BEHAVIOR_FP_LIMIT_KEY = "widget.behavior_rate_limit_per_day"
_BEHAVIOR_SESSION_MAX_KEY = "widget.behavior_session_max_events"
_SCREENSHOT_MAX_BYTES_KEY = "widget.screenshot_max_bytes"


class WidgetError(Exception):
    """带 HTTP 状态码的业务异常，控制器直接转 HTTPException"""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _normalize_page_url(url: Optional[str]) -> str:
    """统计/高频聚合用：去掉 query 和 fragment，只留路径"""
    if not url:
        return ""
    u = str(url).strip()
    for sep in ("#", "?"):
        idx = u.find(sep)
        if idx >= 0:
            u = u[:idx]
    return u[:512]


def _norm_origin(value: Optional[str]) -> str:
    """Origin/Referer 归一化为 scheme://host[:port]"""
    if not value:
        return ""
    v = value.strip()
    if v.startswith("http"):
        parts = v.split("/")
        if len(parts) >= 3:
            return f"{parts[0]}//{parts[2]}"
    return v


def _check_origin(project: WidgetProjectModel, request) -> None:
    """来源白名单校验：allowed_origins 为空=放行（方便本地 dev）"""
    allowed = project.allowed_origins or []
    if not allowed:
        return
    origin = _norm_origin(request.headers.get("origin")) or _norm_origin(request.headers.get("referer"))
    allowed_set = {_norm_origin(a) for a in allowed if a}
    if origin not in allowed_set:
        raise WidgetError(403, f"Origin not allowed: {origin or 'unknown'}")


def sanitize_trajectory(trajectory: Any) -> Dict[str, Any]:
    """清洗客户端上报的轨迹：
    - 只保留白名单字段（杜绝误传的输入值/请求体等敏感内容）
    - 截断超长文本、限制各类事件条数、整体体积上限
    """
    if not isinstance(trajectory, dict):
        return {"capturedWindowMs": 0, "events": []}
    events = trajectory.get("events")
    if not isinstance(events, list):
        events = []

    cleaned: List[Dict[str, Any]] = []
    snippet_count = 0
    for ev in events[: MAX_EVENTS * 2]:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type", ""))[:16]
        allowed = _TRAJECTORY_EVENT_FIELDS.get(ev_type)
        if not allowed:
            continue
        item: Dict[str, Any] = {}
        for key in allowed:
            val = ev.get(key)
            if val is None:
                continue
            if key in _NUMERIC_EVENT_KEYS:
                # 数值字段强转：非数字一律丢弃（防 "<script>" 混进 status 等）
                try:
                    item[key] = int(val)
                except (TypeError, ValueError):
                    continue
                continue
            if key in ("x", "y"):
                # 点击坐标只放行百分比格式（后台直接拼 style，防止 CSS/HTML 注入）
                if _valid_percent(val):
                    item[key] = val
                continue
            if isinstance(val, str):
                val = val[:300 if key in ("respSnippet", "stack", "message") else 512]
            elif isinstance(val, (int, float)):
                if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                    val = 0
                val = val
            else:
                continue
            item[key] = val
        if ev_type == "api":
            # respSnippet 全局最多 5 条（隐私+体积双保险）
            if "respSnippet" in item:
                snippet_count += 1
                if snippet_count > MAX_SNIPPETS:
                    item.pop("respSnippet", None)
            # 强制脱敏兜底（客户端已做一层）
            if "respSnippet" in item:
                item["respSnippet"] = redact_text(item["respSnippet"])
        cleaned.append(item)
        if len(cleaned) >= MAX_EVENTS:
            break

    result = {"capturedWindowMs": int(trajectory.get("capturedWindowMs") or 0), "events": cleaned}
    # 体积兜底：超限则从最旧开始丢
    import json as _json

    while len(_json.dumps(result, ensure_ascii=False)) > MAX_TRAJECTORY_BYTES and result["events"]:
        result["events"].pop(0)
    return result


_SENSITIVE_KEY_PATTERN = (
    r'(?i)("(?:password|passwd|pwd|token|secret|authorization|api[_-]?key|access[_-]?token)'
    r'"(?:\s*:\s*)")[^"]*(")'
)
# 日志/URL 常见 key=value 形态（password=abc、token: abc、Bearer xxx）
_SENSITIVE_KV_PATTERN = (
    r'(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|access[_-]?token|authorization)'
    r'(\s*[=:]\s*)[\w.\-+/=_]{3,}'
)


def redact_text(text: str) -> str:
    """脱敏：JSON 风格与 key=value / Bearer 形态的敏感键值一律打码（响应体片段与宿主日志共用）"""
    import re

    if not text:
        return text
    text = re.sub(_SENSITIVE_KEY_PATTERN, r'\1***\2', text)
    return re.sub(_SENSITIVE_KV_PATTERN, r'\1\2***', text)


def _today_start() -> datetime:
    now = datetime.now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _compute_priority(problem_type: str, page_url: str, project_id: str, session: Session) -> tuple:
    """规则分诊：类型定基准优先级；同(项目+类型+页面)达到阈值 -> hot + 升一级(P1封顶)"""
    from app.shared.config import settings

    base = PRIORITY_BY_TYPE.get(problem_type, "P4")
    normalized = _normalize_page_url(page_url)
    threshold = int(settings.get(_HOT_THRESHOLD_KEY, 5) or 5)
    hot = 0
    if normalized:
        count = session.query(func.count(WidgetFeedbackModel.id)).filter(
            WidgetFeedbackModel.project_id == project_id,
            WidgetFeedbackModel.problem_type == problem_type,
            WidgetFeedbackModel.page_url == normalized,
        ).scalar() or 0
        # count 为"已有条数"，本条是第 count+1 条，达到阈值即触发
        if count + 1 >= threshold:
            hot = 1
            level = PRIORITY_ORDER.get(base, 4)
            base = f"P{max(1, level - 1)}"
    return base, hot


# SQLite（非 MySQL）积分账本进程内互斥：GET_LOCK 不可用时的串行化兜底（单 worker 部署）
import threading as _threading
_SQLITE_POINTS_LOCK = _threading.Lock()


def _award_points(
    session: Session,
    project: WidgetProjectModel,
    feedback: WidgetFeedbackModel,
) -> int:
    """发放积分并记账；返回实发分。

    并发安全：同一 (project, host_user_id) 用 MySQL GET_LOCK 串行化
    「读余额 -> 写流水 -> 提交」，避免并发提交拿到相同 prev_balance 导致
    balance_after 快照重复/错账。关键实现点：
    - 全程使用一条独立裸连接（engine.connect()）：GET_LOCK 是连接级锁，
      Session.commit() 会把 ORM 连接还回池，再执行 RELEASE_LOCK 可能换到
      另一条连接，导致原连接带锁回池永久持有 -> 后续全部 GET_LOCK 超时。
    - 积分必须绑定用户（对账锚点），未绑定的反馈一律不发。
    """
    points = int(project.reward_points_per_feedback or 0)
    if points <= 0 or not feedback.host_user_id:
        return 0

    from app.infrastructure.persistence.database import engine, acquire_user_lock, release_user_lock
    import threading as _threading

    lock_key = f"widget_points_{project.id}_{feedback.host_user_id}"
    if not engine.url.drivername.startswith("mysql"):
        # SQLite 无 GET_LOCK：进程内互斥兜底（部署为单 worker；防并发提交读到相同余额导致错账）
        if not _SQLITE_POINTS_LOCK.acquire(timeout=10):
            raise WidgetError(503, "系统繁忙，请稍后重试")
    with engine.connect() as conn:
        if not acquire_user_lock(conn, lock_key, 10):
            raise WidgetError(503, "系统繁忙，请稍后重试")
        try:
            prev_balance = conn.execute(
                text("SELECT COALESCE(SUM(points), 0) FROM widget_point_ledger "
                     "WHERE project_id = :p AND host_user_id = :u"),
                {"p": project.id, "u": feedback.host_user_id},
            ).scalar() or 0
            balance_after = int(prev_balance) + points
            conn.execute(
                text("INSERT INTO widget_point_ledger "
                     "(id, project_id, feedback_id, host_user_id, holder_contact, "
                     "holder_fingerprint, points, balance_after, reason, create_date) "
                     "VALUES (:id, :p, :f, :u, :c, :fp, :pt, :ba, :r, :cd)"),
                {
                    "id": generate_id(),
                    "p": project.id,
                    "f": feedback.id,
                    "u": feedback.host_user_id,
                    "c": feedback.contact,
                    "fp": feedback.fingerprint,
                    "pt": points,
                    "ba": balance_after,
                    "r": "feedback_submitted",
                    "cd": datetime.now(),
                },
            )
            conn.commit()
            feedback.reward_points = points
            return points
        except Exception:
            conn.rollback()
            raise
        finally:
            # 与 GET_LOCK 同一条连接上释放（GET_LOCK 为连接级锁，commit 后仍持有）
            release_user_lock(conn, lock_key)
            if not engine.url.drivername.startswith("mysql"):
                _SQLITE_POINTS_LOCK.release()


def create_reward_event(
    session: Session,
    project: WidgetProjectModel,
    feedback: WidgetFeedbackModel,
) -> Optional[WidgetRewardEventModel]:
    """写发奖通知 outbox（有回调地址才发信）"""
    if not project.reward_callback_url:
        return None
    event_id = generate_id()
    payload = {
        "event": "reward.granted",
        "eventId": event_id,
        "projectKey": project.project_key,
        "feedbackId": feedback.id,
        "points": feedback.reward_points,
        "priority": feedback.priority,
        "problemType": feedback.problem_type,
        "user": {
            "hostUserId": feedback.host_user_id,
            "fingerprint": feedback.fingerprint,
            "contact": feedback.contact,
        },
        "createdAt": datetime.now().isoformat(timespec="seconds"),
    }
    event = WidgetRewardEventModel(
        id=generate_id(),
        event_id=event_id,
        project_id=project.id,
        feedback_id=feedback.id,
        payload=payload,
        status="pending",
    )
    session.add(event)
    return event


_PICKED_TEXT_KEYS = ("tag", "text", "selector", "pageUrl")
_PICKED_TEXT_LIMITS = {"tag": 32, "text": 80, "selector": 512, "pageUrl": 512}
MAX_PICKED_ELEMENTS = 10  # 单条反馈最多圈选元素数（SDK 同步限制）


def _sanitize_picked_element(el: Any) -> Optional[Dict[str, Any]]:
    """圈选元素信息清洗：字符串截断；rect 只放行百分比格式（复用坐标白名单，防 CSS/HTML 注入）。
    html/ancestors 为结构上下文（AI 溯源用）：html 截断为纯文本片段不执行；ancestors 逐层白名单。"""
    if not isinstance(el, dict):
        return None
    out: Dict[str, Any] = {}
    for key in _PICKED_TEXT_KEYS:
        val = el.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()[:_PICKED_TEXT_LIMITS[key]]
    html_val = el.get("html")
    if isinstance(html_val, str) and html_val.strip():
        out["html"] = html_val.strip()[:400]
    anc = el.get("ancestors")
    if isinstance(anc, list):
        clean_anc: List[Dict[str, str]] = []
        for a in anc[:6]:
            if not isinstance(a, dict):
                continue
            item: Dict[str, str] = {}
            for k, lim in (("tag", 16), ("id", 64), ("cls", 128)):
                v = a.get(k)
                if isinstance(v, str) and v.strip():
                    item[k] = v.strip()[:lim]
            if item.get("tag"):
                clean_anc.append(item)
        if clean_anc:
            out["ancestors"] = clean_anc
    rect = el.get("rect")
    if isinstance(rect, dict):
        clean_rect = {k: rect[k] for k in ("x", "y", "w", "h") if _valid_percent(rect.get(k))}
        if clean_rect:
            out["rect"] = clean_rect
    return out or None


def _sanitize_picked_elements(items: Any) -> List[Dict[str, Any]]:
    """圈选元素数组清洗：逐个走单元素白名单，最多保留 MAX_PICKED_ELEMENTS 个。"""
    if not isinstance(items, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in items[:MAX_PICKED_ELEMENTS]:
        clean = _sanitize_picked_element(item)
        if clean:
            out.append(clean)
    return out


def effective_capture_level(project_level: Any) -> str:
    """项目采集级别被 env 上限（widget.capture_max_level，默认 test）裁剪：user < test。"""
    from app.shared.config import settings

    level = str(project_level or "user").lower()
    if level not in CAPTURE_LEVELS:
        level = "user"
    cap = str(settings.get("widget.capture_max_level", "test") or "test").lower()
    if cap not in CAPTURE_LEVELS:
        cap = "test"
    return level if CAPTURE_LEVELS.index(level) <= CAPTURE_LEVELS.index(cap) else cap


def _validate_screenshot(dataurl: Any) -> Optional[str]:
    """截图 dataURL 校验：只收 jpeg/png base64，尺寸上限可配（防滥用）"""
    from app.shared.config import settings

    if not dataurl or not isinstance(dataurl, str):
        return None
    if not dataurl.startswith("data:image/jpeg;base64,") and not dataurl.startswith("data:image/png;base64,"):
        return None
    max_bytes = int(settings.get(_SCREENSHOT_MAX_BYTES_KEY, 800_000) or 800_000)
    if len(dataurl) > max_bytes:
        return None
    return dataurl[:max_bytes]


def save_behavior_events(
    session: Session,
    project: WidgetProjectModel,
    events: List[Dict[str, Any]],
    fingerprint: Optional[str],
    host_user_id: Optional[str],
    session_id: str,
    client_ip: Optional[str],
) -> int:
    """批量落库会话行为事件（已清洗）。单会话总量超限则拒绝（防灌库）。返回入库条数。"""
    from app.shared.config import settings

    if not session_id or not isinstance(events, list) or not events:
        raise WidgetError(422, "session_id 与 events 必填")
    session_max = int(settings.get(_BEHAVIOR_SESSION_MAX_KEY, 800) or 800)
    existing = session.query(func.count(WidgetBehaviorEventModel.id)).filter(
        WidgetBehaviorEventModel.session_id == session_id
    ).scalar() or 0
    if existing >= session_max:
        raise WidgetError(429, "会话行为容量已满")
    allowed = 0
    for ev in events[:50]:
        if not isinstance(ev, dict):
            continue
        cleaned = sanitize_trajectory({"capturedWindowMs": 0, "events": [ev]})["events"]
        if not cleaned:
            continue
        item = cleaned[0]
        session.add(WidgetBehaviorEventModel(
            id=generate_id(),
            project_id=project.id,
            session_id=str(session_id)[:64],
            fingerprint=(fingerprint or "")[:64] or None,
            host_user_id=(host_user_id or "")[:128] or None,
            page_url=_normalize_page_url(item.get("pageUrl") or item.get("url")) or None,
            event_type=str(item.get("type", ""))[:16],
            payload=item,
            client_ip=client_ip,
        ))
        allowed += 1
    session.commit()
    return allowed


def get_behavior_events(session: Session, feedback: WidgetFeedbackModel, limit: int = 200) -> List[Dict[str, Any]]:
    """取反馈关联会话的行为流：反馈提交前后各留一段，按时间正序（同秒内按事件相对时间 t 排序）。"""
    if not feedback.session_id:
        return []
    rows = session.query(WidgetBehaviorEventModel).filter(
        WidgetBehaviorEventModel.session_id == feedback.session_id,
        WidgetBehaviorEventModel.project_id == feedback.project_id,
    ).order_by(WidgetBehaviorEventModel.create_date.asc()).limit(limit).all()
    rows.sort(key=lambda r: (r.create_date, (r.payload or {}).get("t") or 0))
    return [
        {
            "t": r.create_date.isoformat(timespec="seconds") if r.create_date else None,
            "type": r.event_type,
            "pageUrl": r.page_url,
            "payload": r.payload,
        }
        for r in rows
    ]


def submit_feedback(session: Session, payload: Dict[str, Any], request) -> Dict[str, Any]:
    """公开上报入口（不含 RAGFlow 调用，question 的回答由控制器层补充）

    返回 {feedback, project, rewardEvent, answer}，由控制器组装响应与后台任务。
    抛出 WidgetError(4xx)。
    """
    project = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == str(payload.get("projectKey") or "").strip()
    ).first()
    if not project:
        raise WidgetError(404, "Unknown project key")
    if not project.enabled:
        raise WidgetError(403, "Project disabled")

    _check_origin(project, request)

    content = str(payload.get("content") or "").strip()
    if len(content) < 2:
        raise WidgetError(422, "反馈内容太短")
    if len(content) > 2000:
        raise WidgetError(422, "反馈内容过长(>2000)")

    problem_type = str(payload.get("problemType") or "other").strip().lower()
    if problem_type not in PROBLEM_TYPES:
        problem_type = "other"

    fingerprint = str(payload.get("fingerprint") or "")[:64] or None
    host_user_id = str(payload.get("hostUserId") or "")[:128] or None
    user_source = str(payload.get("userSource") or "")[:16] or None
    reporter_role = str(payload.get("reporterRole") or "user").strip().lower()[:16]
    if reporter_role not in REPORTER_ROLES:
        reporter_role = "user"
    picked_elements = _sanitize_picked_elements(payload.get("pickedElements"))
    picked_element = _sanitize_picked_element(payload.get("pickedElement"))
    if not picked_elements and picked_element:
        picked_elements = [picked_element]  # 兼容只发单个 pickedElement 的旧 SDK
    picked_element = picked_elements[0] if picked_elements else None  # 旧字段=第一个
    contact = str(payload.get("contact") or "")[:128] or None
    client_ip = request.client.host if request.client else None

    # 限流：同一浏览器指纹 5 条/天，同一 IP 20 条/天
    from app.shared.config import settings

    fp_limit = int(settings.get(_RATE_LIMIT_FINGERPRINT_KEY, 5) or 5)
    ip_limit = int(settings.get(_RATE_LIMIT_IP_KEY, 20) or 20)
    today = _today_start()
    if fingerprint:
        fp_count = session.query(func.count(WidgetFeedbackModel.id)).filter(
            WidgetFeedbackModel.fingerprint == fingerprint,
            WidgetFeedbackModel.project_id == project.id,
            WidgetFeedbackModel.create_date >= today,
        ).scalar() or 0
        if fp_count >= fp_limit:
            raise WidgetError(429, "反馈太频繁，请明天再来")
    if client_ip and ip_limit > 0:
        ip_count = session.query(func.count(WidgetFeedbackModel.id)).filter(
            WidgetFeedbackModel.client_ip == client_ip,
            WidgetFeedbackModel.project_id == project.id,
            WidgetFeedbackModel.create_date >= today,
        ).scalar() or 0
        if ip_count >= ip_limit:
            raise WidgetError(429, "反馈太频繁，请明天再来")

    trajectory = sanitize_trajectory(payload.get("trajectory"))
    viewport = payload.get("viewport") or {}

    priority, hot = _compute_priority(problem_type, payload.get("pageUrl"), project.id, session)

    feedback = WidgetFeedbackModel(
        id=generate_id(),
        project_id=project.id,
        feedback_type="text",
        problem_type=problem_type,
        content=content,
        contact=contact,
        host_user_id=host_user_id,
        user_source=user_source,
        reporter_role=reporter_role,
        picked_element=picked_element,
        picked_elements=picked_elements or None,
        fingerprint=fingerprint,
        page_url=_normalize_page_url(payload.get("pageUrl")) or None,
        page_title=str(payload.get("pageTitle") or "")[:255] or None,
        user_agent=str(payload.get("userAgent") or "")[:255] or None,
        viewport_width=int(viewport.get("w") or 0) or None,
        viewport_height=int(viewport.get("h") or 0) or None,
        trajectory_json=trajectory,
        event_count=len(trajectory.get("events", [])),
        session_id=str(payload.get("sessionId") or "")[:64] or None,
        screenshot=_validate_screenshot(payload.get("screenshot")),
        status="pending_fix",
        capture_level=effective_capture_level(project.capture_level),
        sdk_version=str(payload.get("sdkVersion") or "")[:16] or None,
        priority=priority,
        hot=hot,
        client_ip=client_ip,
    )
    session.add(feedback)
    session.flush()  # 拿到关联所需的 id
    # 先落库反馈本身（发分环节失败不影响反馈记录）
    session.commit()

    # 发分走独立裸连接串行化（详见 _award_points）；返回值写回 feedback.reward_points
    points = _award_points(session, project, feedback)
    reward_event = create_reward_event(session, project, feedback)
    session.commit()

    logger.info(f"[widget] 新反馈 project={project.project_key} type={problem_type} "
                f"priority={priority} hot={hot} points={points} id={feedback.id}")
    return {
        "feedback": feedback,
        "project": project,
        "rewardEvent": reward_event,
    }


def get_balance(session: Session, project_key: str, host_user_id: str) -> Dict[str, Any]:
    project = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == project_key.strip()
    ).first()
    if not project:
        raise WidgetError(404, "Unknown project key")
    balance = session.query(func.coalesce(func.sum(WidgetPointLedgerModel.points), 0)).filter(
        WidgetPointLedgerModel.project_id == project.id,
        WidgetPointLedgerModel.host_user_id == host_user_id.strip(),
    ).scalar() or 0
    count = session.query(func.count(WidgetFeedbackModel.id)).filter(
        WidgetFeedbackModel.project_id == project.id,
        WidgetFeedbackModel.host_user_id == host_user_id.strip(),
    ).scalar() or 0
    return {"balance": int(balance), "feedbackCount": int(count)}


def list_feedbacks(
    session: Session,
    page: int = 1,
    page_size: int = 20,
    project_id: Optional[str] = None,
    project_key: Optional[str] = None,
    status: Optional[str] = None,
    problem_type: Optional[str] = None,
    priority: Optional[str] = None,
    hot: Optional[int] = None,
    keyword: Optional[str] = None,
    days: Optional[int] = None,
    reporter_role: Optional[str] = None,
    ai_acceptance: Optional[str] = None,
    dev_acceptance: Optional[str] = None,
    qa_acceptance: Optional[str] = None,
    project_ids_in: Optional[List[str]] = None,
    host_user_id: Optional[str] = None,
) -> Dict[str, Any]:
    query = session.query(WidgetFeedbackModel)
    if host_user_id:
        query = query.filter(WidgetFeedbackModel.host_user_id == host_user_id.strip()[:128])
    if project_ids_in is not None:
        if not project_ids_in:
            return {"total": 0, "list": []}  # 范围为空列表 = 无任何可见项目
        query = query.filter(WidgetFeedbackModel.project_id.in_(project_ids_in))
    if project_key:
        p = session.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == project_key).first()
        if not p:
            raise WidgetError(404, "Unknown project key")
        project_id = p.id
    if project_id:
        query = query.filter(WidgetFeedbackModel.project_id == project_id)
    if status:
        query = query.filter(WidgetFeedbackModel.status == status)
    if problem_type:
        query = query.filter(WidgetFeedbackModel.problem_type == problem_type)
    if priority:
        query = query.filter(WidgetFeedbackModel.priority == priority)
    if reporter_role:
        query = query.filter(WidgetFeedbackModel.reporter_role == reporter_role)
    if ai_acceptance:
        query = query.filter(WidgetFeedbackModel.ai_acceptance == ai_acceptance)
    if dev_acceptance:
        query = query.filter(WidgetFeedbackModel.dev_acceptance == dev_acceptance)
    if qa_acceptance:
        query = query.filter(WidgetFeedbackModel.qa_acceptance == qa_acceptance)
    if hot is not None:
        query = query.filter(WidgetFeedbackModel.hot == (1 if hot else 0))
    if keyword:
        like = f"%{keyword.strip()}%"
        query = query.filter(WidgetFeedbackModel.content.like(like))
    if days:
        query = query.filter(WidgetFeedbackModel.create_date >= datetime.now() - timedelta(days=days))

    total = query.count()
    rows = (
        query.order_by(WidgetFeedbackModel.create_date.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {"total": total, "list": rows}


def feedback_to_dict(fb: WidgetFeedbackModel, include_trajectory: bool = False,
                     include_screenshot: bool = False) -> Dict[str, Any]:
    data = {
        "id": fb.id,
        "projectId": fb.project_id,
        "feedbackType": fb.feedback_type,
        "problemType": fb.problem_type,
        "content": fb.content,
        "contact": fb.contact,
        "hostUserId": fb.host_user_id,
        "userSource": fb.user_source,
        "reporterRole": fb.reporter_role or "user",
        "pickedElement": fb.picked_element,  # 旧字段=第一个（老消费者兼容）
        "pickedElements": fb.picked_elements or ([fb.picked_element] if fb.picked_element else []),
        "sessionId": fb.session_id,
        "fingerprint": fb.fingerprint,
        "pageUrl": fb.page_url,
        "pageTitle": fb.page_title,
        "userAgent": fb.user_agent,
        "viewport": {"w": fb.viewport_width, "h": fb.viewport_height},
        "eventCount": fb.event_count,
        "hasScreenshot": bool(fb.screenshot),
        "status": fb.status,
        "priority": fb.priority,
        "hot": bool(fb.hot),
        "rewardPoints": fb.reward_points,
        "fixReport": fb.fix_report,
        "aiAcceptance": fb.ai_acceptance or "pending",
        "devAcceptance": fb.dev_acceptance or "pending",
        "qaAcceptance": fb.qa_acceptance or "pending",
        "captureLevel": getattr(fb, "capture_level", None) or "user",
        "sdkVersion": getattr(fb, "sdk_version", None),
        "hasRecording": bool(fb.recording_path),
        "recordingVersion": getattr(fb, "recording_version", None),
        "fixedAt": fb.fixed_at.isoformat(timespec="seconds") if getattr(fb, "fixed_at", None) else None,
        "acceptedAt": fb.accepted_at.isoformat(timespec="seconds") if getattr(fb, "accepted_at", None) else None,
        "answerText": fb.answer_text,
        "adminNote": fb.admin_note,
        "createDate": fb.create_date.isoformat(timespec="seconds") if fb.create_date else None,
    }
    if include_trajectory:
        data["trajectory"] = fb.trajectory_json or {"capturedWindowMs": 0, "events": []}
    if include_screenshot and fb.screenshot:
        data["screenshot"] = fb.screenshot
    return data


def project_to_dict(p: WidgetProjectModel, include_secret: bool = False) -> Dict[str, Any]:
    data = {
        "id": p.id,
        "projectKey": p.project_key,
        "name": p.name,
        "allowedOrigins": p.allowed_origins or [],
        "rewardPointsPerFeedback": p.reward_points_per_feedback,
        "rewardRequiresUser": bool(p.reward_requires_user),
        "rewardCallbackUrl": p.reward_callback_url,
        "ragflowChatId": p.ragflow_chat_id,
        "enabled": bool(p.enabled),
        "captureLevel": getattr(p, "capture_level", None) or "user",
        "remark": p.remark,
        "createDate": p.create_date.isoformat(timespec="seconds") if p.create_date else None,
    }
    if include_secret:
        data["rewardCallbackSecret"] = p.reward_callback_secret
    return data


def get_stats(session: Session, project_key: Optional[str] = None, days: int = 7) -> Dict[str, Any]:
    """统计：类型分布 / 优先级分布 / 高频问题榜（GROUP BY 聚合，不拉全表）"""
    from app.shared.config import settings
    from sqlalchemy import desc

    project_id = None
    if project_key:
        p = session.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == project_key).first()
        if not p:
            raise WidgetError(404, "Unknown project key")
        project_id = p.id

    start = datetime.now() - timedelta(days=days)
    filters = [WidgetFeedbackModel.create_date >= start]
    if project_id:
        filters.append(WidgetFeedbackModel.project_id == project_id)

    def _group_count(column):
        rows = session.query(column, func.count(WidgetFeedbackModel.id)).filter(*filters).group_by(column).all()
        return {k: int(c) for k, c in rows if k is not None}

    by_type = _group_count(WidgetFeedbackModel.problem_type)
    by_priority = _group_count(WidgetFeedbackModel.priority)
    by_status = _group_count(WidgetFeedbackModel.status)
    total = sum(by_type.values())

    # 高频榜：按 (类型, 页面) 分桶计数，取前 10；page_url 允许 NULL，统一按 '' 归组
    page_coalesce = func.coalesce(WidgetFeedbackModel.page_url, "")
    grouped = session.query(
        WidgetFeedbackModel.problem_type,
        page_coalesce,
        func.count(WidgetFeedbackModel.id).label("cnt"),
    ).filter(*filters).group_by(
        WidgetFeedbackModel.problem_type, page_coalesce,
    ).order_by(desc("cnt")).limit(10).all()

    threshold = int(settings.get(_HOT_THRESHOLD_KEY, 5) or 5)
    top_issues = []
    for problem_type, page_url, cnt in grouped:
        sample_filters = list(filters) + [
            WidgetFeedbackModel.problem_type == problem_type,
            page_coalesce == page_url,
        ]
        sample_ids = [r[0] for r in session.query(WidgetFeedbackModel.id).filter(
            *sample_filters).order_by(WidgetFeedbackModel.create_date.desc()).limit(5).all()]
        prio_rows = session.query(WidgetFeedbackModel.priority).filter(*sample_filters).distinct().all()
        top_issues.append({
            "problemType": problem_type,
            "pageUrl": page_url or "",
            "count": int(cnt),
            "hot": int(cnt) >= threshold,
            "priorities": sorted({r[0] for r in prio_rows}),
            "sampleIds": sample_ids,
        })

    return {
        "days": days,
        "total": total,
        "byType": by_type,
        "byPriority": by_priority,
        "byStatus": by_status,
        "topIssues": top_issues,
    }


def update_feedback(
    session: Session,
    feedback_id: str,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    admin_note: Optional[str] = None,
    from_agent: bool = False,
) -> WidgetFeedbackModel:
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise WidgetError(404, "Feedback not found")
    if status:
        if status not in FEEDBACK_STATUSES:
            raise WidgetError(422, f"Invalid status: {status}")
        if from_agent and status == "accepted":
            raise WidgetError(403, "验收完(accepted)需人工三关验收，AI 最多标到 fixed")
        fb.status = status
        if status == "fixed" and not fb.fixed_at:
            fb.fixed_at = datetime.now()
        if status == "accepted" and not fb.accepted_at:
            fb.accepted_at = datetime.now()
        if status in ("pending_fix", "fixing", "spam", "wontfix"):
            fb.accepted_at = None
    if priority:
        if priority not in PRIORITY_ORDER:
            raise WidgetError(422, f"Invalid priority: {priority}")
        fb.priority = priority
    if admin_note:
        note = admin_note.strip()
        if from_agent and not note.startswith("[agent]"):
            note = f"[agent] {note}"
        fb.admin_note = note
    session.commit()
    return fb
