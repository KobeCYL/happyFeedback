"""反馈插件 Widget 后台管理接口 - 需要 JWT，仅 super_admin"""

import re
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.application.widget_feedback_service import (
    WidgetError,
    feedback_to_dict,
    list_feedbacks,
    project_to_dict,
    update_feedback,
)
from app.application.widget_reward_dispatcher import resend_failed_event
from app.infrastructure.persistence.database import get_session
from app.infrastructure.persistence.models import (
    WidgetFeedbackDiagnosticsModel,
    WidgetFeedbackModel,
    WidgetProjectModel,
    WidgetRewardEventModel,
)
from app.interfaces.api.auth import get_current_user
from app.shared.utils import generate_id

router = APIRouter(prefix="/widget", tags=["反馈插件-管理"])


def _require_super_admin(current_user: dict) -> None:
    if current_user.get("role") not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")


def _require_roles(current_user: dict, *roles: str) -> None:
    """角色矩阵检查；super_admin（旧 token）视同 admin。"""
    if current_user.get("role") not in ("super_admin",) and current_user.get("role") not in roles:
        raise HTTPException(status_code=403, detail=f"需要角色 {'/'.join(roles)}")


def _scope_ids(current_user: dict) -> list:
    """当前用户可见的项目 id 范围；空=全部。"""
    return current_user.get("project_ids") or []


def _require_in_scope(current_user: dict, project_id: str) -> None:
    ids = _scope_ids(current_user)
    if ids and project_id not in ids:
        raise HTTPException(status_code=403, detail="该项目不在你的关联范围内")


def _http(e: WidgetError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


# ---- Request Models ----

class WidgetProjectUpsertRequest(BaseModel):
    name: str = Field(..., description="项目显示名")
    projectKey: Optional[str] = Field(None, description="项目标识，不传自动生成")
    allowedOrigins: Optional[list] = Field(None, description="来源白名单，空=不限制")
    rewardPointsPerFeedback: int = Field(10, description="每条反馈奖励积分")
    rewardRequiresUser: bool = Field(True, description="必须绑定用户ID才发分")
    rewardCallbackUrl: Optional[str] = Field(None, description="收奖回调地址")
    rewardCallbackSecret: Optional[str] = Field(None, description="验签密钥，不传自动生成")
    ragflowChatId: Optional[str] = Field(None, description="RAGFlow 问答助手ID")
    enabled: bool = Field(True)
    captureLevel: Optional[str] = Field(None, description="采集级别 user/test，空=不改/默认 user")
    remark: Optional[str] = Field(None)


class WidgetFeedbackPatchRequest(BaseModel):
    status: Optional[str] = Field(None, description="pending_fix/fixing/fixed/accepted/wontfix/spam")
    priority: Optional[str] = Field(None, description="P1~P4")
    adminNote: Optional[str] = Field(None, description="处理说明")
    aiAcceptance: Optional[str] = Field(None, description="AI 验收: passed/failed/pending")
    devAcceptance: Optional[str] = Field(None, description="开发验收: passed/failed/pending")
    qaAcceptance: Optional[str] = Field(None, description="测试验收: passed/failed/pending")


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "-", str(name).lower()).strip("-_")
    return slug or "project"


def _norm_capture_level(value: Optional[str]) -> str:
    level = str(value or "user").strip().lower()
    return level if level in ("user", "test") else "user"


def _get_project_or_404(session: Session, project_id: str) -> WidgetProjectModel:
    p = session.query(WidgetProjectModel).filter(WidgetProjectModel.id == project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")
    return p


# ---- 项目管理 ----

@router.get("/projects")
async def list_widget_projects(
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_super_admin(current_user)
    rows = session.query(WidgetProjectModel).order_by(WidgetProjectModel.create_date.desc()).all()
    return {"data": {"list": [project_to_dict(p, include_secret=True) for p in rows]}}


@router.post("/projects")
async def create_widget_project(
    body: WidgetProjectUpsertRequest,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_super_admin(current_user)
    key = (body.projectKey or "").strip() or _slugify(body.name)
    key = re.sub(r"[^a-z0-9_-]", "", key)[:64]
    if not key:
        raise HTTPException(status_code=422, detail="projectKey 无效")
    if session.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == key).first():
        raise HTTPException(status_code=409, detail=f"projectKey 已存在: {key}")

    import secrets as _secrets

    project = WidgetProjectModel(
        id=generate_id(),
        project_key=key,
        name=body.name.strip()[:128],
        allowed_origins=[str(o).strip() for o in (body.allowedOrigins or []) if str(o).strip()] or None,
        reward_points_per_feedback=max(0, int(body.rewardPointsPerFeedback or 0)),
        reward_requires_user=1 if body.rewardRequiresUser else 0,
        reward_callback_url=(body.rewardCallbackUrl or "").strip()[:512] or None,
        reward_callback_secret=(body.rewardCallbackSecret or "").strip()[:128] or f"whsec_{_secrets.token_hex(16)}",
        ragflow_chat_id=(body.ragflowChatId or "").strip()[:128] or None,
        enabled=1 if body.enabled else 0,
        capture_level=_norm_capture_level(body.captureLevel),
        remark=(body.remark or "").strip()[:255] or None,
    )
    session.add(project)
    session.commit()
    return {"data": project_to_dict(project, include_secret=True)}


@router.put("/projects/{project_id}")
async def update_widget_project(
    project_id: str,
    body: WidgetProjectUpsertRequest,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_super_admin(current_user)
    project = _get_project_or_404(session, project_id)
    project.name = body.name.strip()[:128] or project.name
    if body.projectKey and body.projectKey.strip() and body.projectKey.strip() != project.project_key:
        new_key = re.sub(r"[^a-z0-9_-]", "", body.projectKey.strip())[:64]
        exists = session.query(WidgetProjectModel).filter(
            WidgetProjectModel.project_key == new_key,
            WidgetProjectModel.id != project.id,
        ).first()
        if exists:
            raise HTTPException(status_code=409, detail=f"projectKey 已存在: {new_key}")
        project.project_key = new_key
    project.allowed_origins = [str(o).strip() for o in (body.allowedOrigins or []) if str(o).strip()] or None
    project.reward_points_per_feedback = max(0, int(body.rewardPointsPerFeedback or 0))
    project.reward_requires_user = 1 if body.rewardRequiresUser else 0
    project.reward_callback_url = (body.rewardCallbackUrl or "").strip()[:512] or None
    if body.rewardCallbackSecret is not None:
        project.reward_callback_secret = body.rewardCallbackSecret.strip()[:128] or None
    project.ragflow_chat_id = (body.ragflowChatId or "").strip()[:128] or None
    project.enabled = 1 if body.enabled else 0
    if body.captureLevel is not None:  # 空=None=保持原级别；显式传 user/test 才覆盖
        project.capture_level = _norm_capture_level(body.captureLevel)
    project.remark = (body.remark or "").strip()[:255] or None
    session.commit()
    return {"data": project_to_dict(project, include_secret=True)}


# ---- 反馈列表与流转 ----

@router.get("/feedbacks")
async def list_widget_feedbacks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    project_key: Optional[str] = Query(None, alias="project_key"),
    status: Optional[str] = Query(None),
    problem_type: Optional[str] = Query(None, alias="problem_type"),
    reporter_role: Optional[str] = Query(None, alias="reporter_role"),
    priority: Optional[str] = Query(None),
    hot: Optional[int] = Query(None),
    keyword: Optional[str] = Query(None),
    host_user_id: Optional[str] = Query(None, alias="host_user_id"),
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_roles(current_user, "admin", "pm", "dev", "tester")
    scope = _scope_ids(current_user)
    try:
        result = list_feedbacks(
            session, page, page_size,
            project_key=project_key, status=status, problem_type=problem_type,
            reporter_role=reporter_role,
            priority=priority, hot=hot, keyword=keyword, host_user_id=host_user_id,
            project_ids_in=scope or None,
        )
    except WidgetError as e:
        raise _http(e)

    project_ids = {r.project_id for r in result["list"]}
    project_map = {}
    if project_ids:
        for p in session.query(WidgetProjectModel).filter(WidgetProjectModel.id.in_(project_ids)).all():
            project_map[p.id] = p
    return {
        "data": {
            "total": result["total"],
            "list": [
                {**feedback_to_dict(r), "projectKey": project_map[r.project_id].project_key,
                 "projectName": project_map[r.project_id].name}
                for r in result["list"]
            ],
        }
    }


@router.get("/feedbacks/{feedback_id}")
async def get_widget_feedback(
    feedback_id: str,
    include_screenshot: bool = Query(False, alias="include_screenshot"),
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_roles(current_user, "admin", "pm", "dev", "tester")
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise HTTPException(status_code=404, detail="Feedback not found")
    _require_in_scope(current_user, fb.project_id)
    events = session.query(WidgetRewardEventModel).filter(
        WidgetRewardEventModel.feedback_id == feedback_id
    ).all()
    from app.application.widget_capture_service import get_diagnostics, get_host_diagnostics
    from app.application.widget_feedback_service import get_behavior_events

    diagnostics = get_diagnostics(session, feedback_id)
    trace_id = None
    if diagnostics:
        drow = session.query(WidgetFeedbackDiagnosticsModel).filter(
            WidgetFeedbackDiagnosticsModel.feedback_id == feedback_id).first()
        trace_id = drow.trace_id if drow else None
    host_rows = get_host_diagnostics(session, fb.project_id, trace_id or fb.session_id or "") \
        if (trace_id or fb.session_id) else []

    return {
        "data": {
            **feedback_to_dict(fb, include_trajectory=True, include_screenshot=include_screenshot),
            "behaviorEvents": get_behavior_events(session, fb),
            "diagnostics": diagnostics,
            "hostDiagnostics": host_rows,
            "rewardEvents": [
                {
                    "eventId": ev.event_id,
                    "status": ev.status,
                    "attempts": ev.attempts,
                    "lastError": ev.last_error,
                    "createDate": ev.create_date.isoformat(timespec="seconds") if ev.create_date else None,
                }
                for ev in events
            ],
        }
    }


@router.get("/feedbacks/{feedback_id}/recording")
async def get_widget_feedback_recording(
    feedback_id: str,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """会话录制文件（gzip rrweb JSON）下载（后台回放器拉取）"""
    import os

    from fastapi.responses import Response as _Response

    from app.application.widget_capture_service import RECORDING_DIR

    _require_super_admin(current_user)
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb or not fb.recording_path:
        raise HTTPException(status_code=404, detail="Recording not found")
    # 路径只允许位于 RECORDING_DIR 下（防路径穿越）
    safe_root = os.path.abspath(RECORDING_DIR)
    target = os.path.abspath(fb.recording_path)
    if not target.startswith(safe_root) or not os.path.exists(target):
        raise HTTPException(status_code=404, detail="Recording file missing")
    with open(target, "rb") as f:
        content = f.read()
    return _Response(
        content=content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{feedback_id}.rrweb.json.gz"', "X-FB-Encoding": "gzip"},
    )


@router.patch("/feedbacks/{feedback_id}")
async def patch_widget_feedback(
    feedback_id: str,
    body: WidgetFeedbackPatchRequest,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_roles(current_user, "admin", "pm", "dev", "tester")
    fb = session.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == feedback_id).first()
    if not fb:
        raise HTTPException(status_code=404, detail="Feedback not found")
    _require_in_scope(current_user, fb.project_id)
    # 字段级角色矩阵：状态/备注 admin/pm/dev；优先级 admin/pm；dev 验收 admin/dev；qa 验收 admin/tester
    if (body.status or body.adminNote):
        _require_roles(current_user, "admin", "pm", "dev")
    if body.priority:
        _require_roles(current_user, "admin", "pm")
    if body.devAcceptance:
        _require_roles(current_user, "admin", "dev")
    if body.qaAcceptance:
        _require_roles(current_user, "admin", "tester")
    try:
        fb = update_feedback(
            session, feedback_id,
            status=body.status, priority=body.priority, admin_note=body.adminNote,
        )
        # 三关验收（按上方矩阵放行）
        from app.application.widget_fix_service import set_acceptance
        for gate, val in (("ai", body.aiAcceptance), ("dev", body.devAcceptance), ("qa", body.qaAcceptance)):
            if val:
                fb = set_acceptance(session, feedback_id, gate, val, from_agent=False)
    except WidgetError as e:
        raise _http(e)
    return {"data": feedback_to_dict(fb)}


@router.post("/feedbacks/{feedback_id}/resend-reward")
async def resend_widget_reward(
    feedback_id: str,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """手动重投该反馈的发奖通知（后台任务执行，立即返回）"""
    _require_super_admin(current_user)
    events = session.query(WidgetRewardEventModel).filter(
        WidgetRewardEventModel.feedback_id == feedback_id
    ).all()
    if not events:
        raise HTTPException(status_code=404, detail="该反馈没有发奖通知记录")
    pending = [ev.event_id for ev in events if ev.status != "success"]
    for event_id in pending:
        background_tasks.add_task(resend_failed_event, event_id)
    return {"data": {"resending": pending}}


# ---- 统计 ----

@router.get("/stats")
async def get_widget_stats(
    project_key: Optional[str] = Query(None, alias="project_key"),
    days: int = Query(7, ge=1, le=90),
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_roles(current_user, "admin", "pm", "dev", "tester")
    from app.application.widget_feedback_service import get_stats as _stats

    try:
        return {"data": _stats(session, project_key=project_key, days=days)}
    except WidgetError as e:
        raise _http(e)


@router.get("/dashboard")
async def get_widget_dashboard(
    project_key: Optional[str] = Query(None, alias="project_key"),
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """项目看板：状态漏斗/角色×类型矩阵/三关验收进度/Top 反馈者/按日趋势（全员可看，范围过滤）"""
    _require_roles(current_user, "admin", "pm", "dev", "tester")
    if project_key:
        from app.infrastructure.persistence.models import WidgetProjectModel
        p = session.query(WidgetProjectModel).filter(
            WidgetProjectModel.project_key == project_key.strip()).first()
        if not p:
            raise HTTPException(status_code=404, detail="Unknown project key")
        _require_in_scope(current_user, p.id)
    from app.application.widget_fix_service import get_dashboard

    try:
        return {"data": get_dashboard(session, project_key=project_key, days=days)}
    except WidgetError as e:
        raise _http(e)
