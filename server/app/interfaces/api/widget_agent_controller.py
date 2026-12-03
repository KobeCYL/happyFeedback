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
from app.application.widget_fix_service import submit_fix_report, set_acceptance
from app.infrastructure.persistence.database import get_session
from app.infrastructure.persistence.models import WidgetFeedbackModel, WidgetProjectModel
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
    status: Optional[str] = Field(None, description="pending_fix/fixing/fixed/accepted/wontfix/spam；accepted 为人工验收专属，AI 置 403")
    priority: Optional[str] = Field(None, description="P1~P4")
    adminNote: Optional[str] = Field(None, description="修复/分诊说明（自动加 [agent] 前缀）")


class AgentFixReportRequest(BaseModel):
    """AI 修复报告（闭环七要素的核心字段）"""
    currentStory: str = Field(..., description="现状（用户故事口述：现在坏成什么样）")
    rootCause: str = Field(..., description="本质原因（代码级根因）")
    expectedStories: list = Field(..., description="未来期望（用户故事版本，1~5 条，剧本要求写满 5 条）")
    solution: str = Field(..., description="解决方案（改了什么文件什么逻辑）")
    verified: bool = Field(True, description="AI 自验结果：True=已验证通过")


class AgentAcceptanceRequest(BaseModel):
    gate: str = Field(..., description="ai/dev/qa；AI 只允许 ai 关，dev/qa 返回 403")
    result: str = Field(..., description="pending/passed/failed")


@router.get("/feedbacks")
async def agent_list_feedbacks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    project_key: Optional[str] = Query(None, alias="project_key"),
    project_id: Optional[str] = Query(None, alias="project_id"),
    status: Optional[str] = Query(None),
    problem_type: Optional[str] = Query(None, alias="problem_type"),
    reporter_role: Optional[str] = Query(None, alias="reporter_role"),
    ai_acceptance: Optional[str] = Query(None, alias="ai_acceptance"),
    dev_acceptance: Optional[str] = Query(None, alias="dev_acceptance"),
    qa_acceptance: Optional[str] = Query(None, alias="qa_acceptance"),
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
            project_id=project_id, project_key=project_key, status=status, problem_type=problem_type,
            reporter_role=reporter_role,
            ai_acceptance=ai_acceptance, dev_acceptance=dev_acceptance, qa_acceptance=qa_acceptance,
            priority=priority, hot=hot, keyword=keyword, days=days,
        )
    except WidgetError as e:
        raise _http(e)
    rows = result["list"]
    # 补 projectKey（agent 行此前不带，AI 无法判断归属）
    proj_ids = {r.project_id for r in rows}
    key_map = {}
    if proj_ids:
        projs = session.query(WidgetProjectModel).filter(WidgetProjectModel.id.in_(proj_ids)).all()
        key_map = {p.id: p.project_key for p in projs}
    items = []
    for r in rows:
        d = feedback_to_dict(r)
        d["projectKey"] = key_map.get(r.project_id)
        items.append(d)
    return {
        "data": {
            "total": result["total"],
            "list": items,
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
    from app.application.widget_capture_service import get_diagnostics, get_host_diagnostics
    from app.application.widget_feedback_service import get_behavior_events

    diagnostics = get_diagnostics(session, feedback_id)
    host_rows = []
    if diagnostics:
        from app.infrastructure.persistence.models import WidgetFeedbackDiagnosticsModel
        drow = session.query(WidgetFeedbackDiagnosticsModel).filter(
            WidgetFeedbackDiagnosticsModel.feedback_id == feedback_id).first()
        if drow and drow.trace_id:
            host_rows = get_host_diagnostics(session, fb.project_id, drow.trace_id)

    return {
        "data": {
            **feedback_to_dict(fb, include_trajectory=True, include_screenshot=include_screenshot),
            "behaviorEvents": get_behavior_events(session, fb),
            "diagnostics": diagnostics,
            "hostDiagnostics": host_rows,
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


@router.post("/feedbacks/{feedback_id}/fix-report")
async def agent_submit_fix_report(
    feedback_id: str,
    body: AgentFixReportRequest,
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """AI 修复报告：现状故事/根因/期望故事×5/方案/AI自验 → 通过则自动 fixed + ai=passed"""
    try:
        fb = submit_fix_report(session, feedback_id, body.model_dump(), from_agent=True)
    except WidgetError as e:
        raise _http(e)
    return {"data": feedback_to_dict(fb)}


@router.post("/feedbacks/{feedback_id}/acceptance")
async def agent_set_acceptance(
    feedback_id: str,
    body: AgentAcceptanceRequest,
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """验收关设置。AI 仅限 ai 关（fix-report 已自动置）；dev/qa 关 403。"""
    try:
        fb = set_acceptance(session, feedback_id, body.gate, body.result, from_agent=True)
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


@router.get("/dashboard")
async def agent_dashboard(
    project_key: Optional[str] = Query(None, alias="project_key"),
    days: int = Query(30, ge=1, le=365),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """看板数据（AI 盘子用）：状态漏斗/角色×类型/三关验收进度/Top 反馈者/按日趋势"""
    from app.application.widget_fix_service import get_dashboard

    try:
        return {"data": get_dashboard(session, project_key=project_key, days=days)}
    except WidgetError as e:
        raise _http(e)


# ---- AI 一键接入（S7）：项目列表 / 建项目（受开关）/ 嵌入指南 ----

def _require_agent_project_write() -> None:
    if not bool(settings.get("widget.agent_project_write", False)):
        raise HTTPException(status_code=403, detail="AI 建项目未开放（widget.agent_project_write=false）")


@router.get("/projects")
async def agent_list_projects(
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """项目列表（AI 用 project_key/project_id 定位；不含密钥）"""
    from app.application.widget_project_service import project_to_sdk_dict

    rows = session.query(WidgetProjectModel).order_by(WidgetProjectModel.create_date.desc()).all()
    base = str(settings.get("widget.public_base_url", "") or "").strip() or ""
    return {"data": {"list": [project_to_sdk_dict(p, base) for p in rows]}}


class AgentProjectCreateRequest(BaseModel):
    name: str = Field(..., description="项目显示名")
    projectKey: Optional[str] = Field(None, description="项目标识（缺省按名称生成）")
    allowedOrigins: Optional[list] = Field(None, description="来源白名单，空=不限制")
    captureLevel: Optional[str] = Field(None, description="user/test")
    rewardPointsPerFeedback: int = Field(10)
    remark: Optional[str] = Field(None)


@router.post("/projects")
async def agent_create_project(
    body: AgentProjectCreateRequest,
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """AI 建项目：受 widget.agent_project_write 开关（默认关）。返回 id/key/嵌入参数。"""
    _require_agent_project_write()
    from app.application.widget_project_service import create_project, project_to_sdk_dict

    try:
        p = create_project(
            session, body.name, project_key=body.projectKey,
            allowed_origins=body.allowedOrigins,
            reward_points_per_feedback=body.rewardPointsPerFeedback,
            capture_level=body.captureLevel,
            remark=body.remark or "created-by-agent",
        )
    except WidgetError as e:
        raise _http(e)
    return {"data": project_to_sdk_dict(p, str(settings.get("widget.public_base_url", "") or ""))}


@router.get("/embed-guide")
async def agent_embed_guide(
    project_key: str = Query(..., alias="project_key"),
    framework: str = Query("html"),
    _=Depends(require_agent_key),
    session: Session = Depends(get_session),
):
    """按框架输出一行接入代码 + 自检命令（AI 照抄即可完成接入）"""
    p = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == project_key.strip()).first()
    if not p:
        raise HTTPException(status_code=404, detail="Unknown project key")
    from app.application.widget_project_service import render_embed_guide

    base = str(settings.get("widget.public_base_url", "") or "").strip() or ""
    sdk_url = f"{base.rstrip('/')}/widget-sdk/feedback-widget.js" if base else "/widget-sdk/feedback-widget.js"
    return {"data": {"projectKey": p.project_key, "sdkUrl": sdk_url,
                     "framework": framework, "guide": render_embed_guide(p.project_key, sdk_url, framework)}}
