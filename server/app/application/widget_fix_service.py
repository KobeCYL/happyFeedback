"""修复闭环服务——修复报告 / 三关验收 / 状态机自动流转

状态机（widget_feedback.status）：
  pending_fix(待修复) → fixing(修复中) → fixed(修复完) → accepted(验收完)
  旁路: wontfix / spam；回归失败从 accepted/fixing 打回 fixing。
三关验收（ai/dev/qa_acceptance）：pending → passed/failed
  - AI 关: submit_fix_report(verified=True) 自动置 passed；verified=False 置 failed
  - 开发/测试关: set_acceptance（admin/对应角色，P3 做角色硬约束）
  - 自动流转: dev 与 qa 同时 passed → accepted(+accepted_at)；dev/qa 任一 failed → fixing
AI(agent) 约束：PATCH 不允许直接设 accepted；人工验收只能走 admin 通道。
"""

from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.application.widget_feedback_service import WidgetError, feedback_to_dict
from app.infrastructure.persistence.models import WidgetFeedbackModel

MAX_EXPECTED_STORIES = 5
_STORY_LIMITS = {"story": 400, "solution": 2000, "rootCause": 1000, "currentStory": 1000}


def _clean_story_list(items: Any) -> list:
    """期望用户故事：1~5 条，每条 ≤400 字；数量不符直接 422（TC-46）。"""
    if not isinstance(items, list):
        raise WidgetError(422, "expectedStories 必须是数组(1~5条用户故事)")
    stories = []
    for it in items[: MAX_EXPECTED_STORIES + 1]:
        if isinstance(it, str) and it.strip():
            stories.append(it.strip()[:_STORY_LIMITS["story"]])
    if not (1 <= len(stories) <= MAX_EXPECTED_STORIES):
        raise WidgetError(422, f"expectedStories 需 1~{MAX_EXPECTED_STORIES} 条，收到 {len(stories)} 条")
    if isinstance(items, list) and len(items) > MAX_EXPECTED_STORIES:
        raise WidgetError(422, f"expectedStories 最多 {MAX_EXPECTED_STORIES} 条")
    return stories


def submit_fix_report(
    session: Session,
    feedback_id: str,
    report: Dict[str, Any],
    from_agent: bool = False,
) -> WidgetFeedbackModel:
    """提交修复报告：{currentStory, rootCause, expectedStories[], solution, verified}
    verified(True默认) → ai=passed + status=fixed；False → ai=failed + status 保持 fixing。"""
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise WidgetError(404, "Feedback not found")
    if not isinstance(report, dict):
        raise WidgetError(422, "修复报告格式错误")

    current_story = str(report.get("currentStory") or "").strip()[:_STORY_LIMITS["currentStory"]]
    root_cause = str(report.get("rootCause") or "").strip()[:_STORY_LIMITS["rootCause"]]
    solution = str(report.get("solution") or "").strip()[:_STORY_LIMITS["solution"]]
    expected = _clean_story_list(report.get("expectedStories"))
    if not current_story or not root_cause or not solution:
        raise WidgetError(422, "currentStory/rootCause/solution 必填（现状故事/本质原因/解决方案）")
    verified = report.get("verified", True)
    verified = bool(verified) if isinstance(verified, bool) else str(verified).lower() == "true"

    fb.fix_report = {
        "currentStory": current_story,
        "rootCause": root_cause,
        "expectedStories": expected,
        "solution": solution,
        "verified": verified,
        "from": "agent" if from_agent else "admin",
        "submittedAt": datetime.now().isoformat(timespec="seconds"),
    }
    fb.ai_acceptance = "passed" if verified else "failed"
    if verified:
        if fb.status in ("pending_fix", "fixing"):
            fb.status = "fixed"
            fb.fixed_at = datetime.now()
    else:
        # AI 自验失败 → 打回修复中
        fb.status = "fixing"
        if not fb.fixed_at:
            pass
    session.commit()
    return fb


def set_acceptance(
    session: Session,
    feedback_id: str,
    gate: str,
    result: str,
    from_agent: bool = False,
) -> WidgetFeedbackModel:
    """设置三关验收。gate: ai/dev/qa；result: passed/failed。
    AI 只允许设 ai 关（from_agent 时 gate=dev/qa 一律 403）；accepted 状态 AI 不可直接设。"""
    if gate not in ("ai", "dev", "qa"):
        raise WidgetError(422, f"gate 需 ai/dev/qa，收到 {gate}")
    if result not in ("pending", "passed", "failed"):
        raise WidgetError(422, f"result 需 pending/passed/failed，收到 {result}")
    if from_agent and gate in ("dev", "qa"):
        raise WidgetError(403, "人工验收(开发/测试)只能由后台成员操作")

    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise WidgetError(404, "Feedback not found")

    setattr(fb, f"{gate}_acceptance", result)

    # 自动流转：dev 与 qa 全 passed → accepted；人工任一 failed → 打回 fixing
    if fb.dev_acceptance == "passed" and fb.qa_acceptance == "passed":
        fb.status = "accepted"
        fb.accepted_at = datetime.now()
    elif gate in ("dev", "qa") and result == "failed":
        fb.status = "fixing"
        fb.accepted_at = None
    session.commit()
    return fb


def get_dashboard(session: Session, project_key: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
    """项目看板：状态漏斗 / 角色×类型矩阵 / 三关验收进度 / Top 反馈者 / 按日趋势。"""
    from datetime import timedelta

    from sqlalchemy import func as _func

    from app.application.widget_feedback_service import PROBLEM_TYPES, FEEDBACK_STATUSES
    from app.infrastructure.persistence.models import WidgetProjectModel

    if not (1 <= days <= 365):
        raise WidgetError(422, "days 需在 1~365")
    since = datetime.now() - timedelta(days=days)
    q = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.create_date >= since)
    project_id = None
    if project_key:
        p = session.query(WidgetProjectModel).filter(
            WidgetProjectModel.project_key == project_key.strip()).first()
        if not p:
            raise WidgetError(404, "Unknown project key")
        project_id = p.id
        q = q.filter(WidgetFeedbackModel.project_id == project_id)
    rows = q.all()

    by_status: Dict[str, int] = {s: 0 for s in FEEDBACK_STATUSES}
    by_role_type: Dict[str, Dict[str, int]] = {
        role: {t: 0 for t in PROBLEM_TYPES} for role in ("user", "pm", "tester")}
    by_day: Dict[str, int] = {}
    reporter_counter: Dict[str, Dict[str, Any]] = {}

    for fb in rows:
        by_status[fb.status] = by_status.get(fb.status, 0) + 1
        role = fb.reporter_role or "user"
        ptype = fb.problem_type or "other"
        if role in by_role_type and ptype in by_role_type[role]:
            by_role_type[role][ptype] += 1
        day = fb.create_date.strftime("%Y-%m-%d") if fb.create_date else "unknown"
        by_day[day] = by_day.get(day, 0) + 1
        key = fb.host_user_id or fb.fingerprint or fb.contact or f"anon:{fb.id[:8]}"
        entry = reporter_counter.setdefault(key, {"key": key, "roles": set(), "count": 0})
        entry["count"] += 1
        if role:
            entry["roles"].add(role)
    top_reporters = sorted(
        ({"key": v["key"], "roles": sorted(v["roles"]), "count": v["count"]}
         for v in reporter_counter.values()),
        key=lambda x: -x["count"])[:10]
    daily = [{"date": d, "count": c} for d, c in sorted(by_day.items()) if d != "unknown"]

    gates = {}
    for gate in ("ai", "dev", "qa"):
        col = getattr(WidgetFeedbackModel, f"{gate}_acceptance")
        sub = q.with_entities(col, _func.count(col)).group_by(col).all()
        gates[gate] = {str(k or "pending"): int(v) for k, v in sub}

    return {
        "days": days,
        "projectKey": project_key,
        "total": len(rows),
        "byStatus": by_status,
        "byRoleType": by_role_type,
        "acceptance": gates,
        "topReporters": top_reporters,
        "daily": daily,
    }
