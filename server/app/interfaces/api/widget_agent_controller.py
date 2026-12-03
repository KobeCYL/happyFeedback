"""反馈插件 Widget Agent 接口 - 供 AI 编程器（ZCode/Claude Code/Codex）经 MCP 读取与回写

鉴权：请求头 X-Widget-Agent-Key 必须等于 config widget.agent_key（默认空=接口关闭）。
只开放 widget 数据的读 + 状态回写，不暴露其他后台能力。
"""

import json
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.application.widget_feedback_service import (
    WidgetError,
    feedback_to_dict,
    list_feedbacks,
    update_feedback,
)
from app.infrastructure.persistence.database import get_session
from app.infrastructure.persistence.models import WidgetFeedbackModel
from app.shared.config import settings

router = APIRouter(prefix="/widget/agent", tags=["反馈插件-Agent"])


def require_agent_key(x_widget_agent_key: Optional[str] = Header(None, alias="X-Widget-Agent-Key")) -> None:
    expected = str(settings.get("widget.agent_key") or "").strip()
    if not expected:
        raise HTTPException(status_code=401, detail="Agent API disabled (widget.agent_key 未配置)")
    if not x_widget_agent_key or x_widget_agent_key != expected:
        raise HTTPException(status_code=401, detail="Invalid agent key")


def _http(e: WidgetError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


class AgentFeedbackPatchRequest(BaseModel):
    status: Optional[str] = Field(None, description="pending_fix/fixing/fixed/accepted/wontfix/spam")
    priority: Optional[str] = Field(None, description="P1~P4")
    adminNote: Optional[str] = Field(None, description="修复/分诊说明（自动加 [agent] 前缀）")


@router.get("/feedbacks")
async def agent_list_feedbacks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    project_key: Optional[str] = Query(None, alias="project_key"),
    status: Optional[str] = Query(None),
    problem_type: Optional[str] = Query(None, alias="problem_type"),
    reporter_role: Optional[str] = Query(None, alias="reporter_role"),
    priority: Optional[str] = Query(None),
    hot: Optional[int] = Query(None),
    keyword: Optional[str] = Query(None),
    days: Optional[int] = Query(None, ge=1, le=365),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    try:
        result = list_feedbacks(
            session, page, page_size,
            project_key=project_key, status=status, problem_type=problem_type,
            reporter_role=reporter_role,
            priority=priority, hot=hot, keyword=keyword, days=days,
        )
    except WidgetError as e:
        raise _http(e)
    return {
        "data": {
            "total": result["total"],
            "list": [feedback_to_dict(r) for r in result["list"]],
        }
    }


@router.get("/feedbacks/{feedback_id}")
async def agent_get_feedback(
    feedback_id: str,
    include_screenshot: bool = Query(False, alias="include_screenshot"),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """反馈详情 + 20s轨迹 + 会话行为流（用户操作历史，AI 修复的上下文背景）"""
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise HTTPException(status_code=404, detail="Feedback not found")
    from app.application.widget_feedback_service import get_behavior_events

    return {
        "data": {
            **feedback_to_dict(fb, include_trajectory=True, include_screenshot=include_screenshot),
            "behaviorEvents": get_behavior_events(session, fb),
        }
    }


@router.patch("/feedbacks/{feedback_id}")
async def agent_patch_feedback(
    feedback_id: str,
    body: AgentFeedbackPatchRequest,
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    try:
        fb = update_feedback(
            session, feedback_id,
            status=body.status, priority=body.priority, admin_note=body.adminNote,
            from_agent=True,
        )
    except WidgetError as e:
        raise _http(e)
    return {"data": feedback_to_dict(fb)}


@router.get("/stats")
async def agent_stats(
    project_key: Optional[str] = Query(None, alias="project_key"),
    days: int = Query(7, ge=1, le=90),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    from app.application.widget_feedback_service import get_stats as _stats

    try:
        return {"data": _stats(session, project_key=project_key, days=days)}
    except WidgetError as e:
        raise _http(e)


@router.get("/export", response_class=PlainTextResponse)
async def agent_export(
    request: Request,
    project_key: Optional[str] = Query(None, alias="project_key"),
    status: Optional[str] = Query(None),
    priority: Optional[str] = Query(None),
    hot: Optional[int] = Query(None),
    days: Optional[int] = Query(None, ge=1, le=365),
    page_size: int = Query(200, ge=1, le=1000),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """JSONL 导出（AI 消费）：每行一条反馈 JSON，含轨迹"""
    try:
        result = list_feedbacks(
            session, 1, page_size,
            project_key=project_key, status=status, priority=priority,
            hot=hot, days=days,
        )
    except WidgetError as e:
        raise _http(e)
    lines = [
        json.dumps(feedback_to_dict(r, include_trajectory=True), ensure_ascii=False)
        for r in result["list"]
    ]
    return PlainTextResponse("\n".join(lines), media_type="application/x-ndjson")
