"""反馈插件 Widget 公开接口 - 嵌入式 SDK 调用，无需登录（Origin 白名单 + 限流防护）"""

from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.application.widget_feedback_service import (
    WidgetError,
    PROBLEM_TYPES,
    PROBLEM_TYPE_LABELS,
    _check_origin,
    _today_start,
    effective_capture_level,
    get_balance,
    save_behavior_events,
    submit_feedback,
    feedback_to_dict,
)
from app.application.widget_ragflow_client import RagflowError, ask_ragflow, fallback_answer
from app.application.widget_reward_dispatcher import deliver_reward_event
from app.infrastructure.persistence.database import get_session
from app.infrastructure.persistence.models import (
    WidgetFeedbackModel,
    WidgetPointLedgerModel,
    WidgetProjectModel,
    WidgetRewardEventModel,
)
from app.shared.config import settings

router = APIRouter(prefix="/widget/public", tags=["反馈插件-公开"])


class WidgetFeedbackSubmitRequest(BaseModel):
    """SDK 上报请求（camelCase，与 feedback-widget.js 对齐）"""
    projectKey: str = Field(..., description="项目标识")
    problemType: Optional[str] = Field("other", description="bug/experience/suggestion/question/other")
    content: str = Field(..., description="用户描述")
    contact: Optional[str] = Field(None, description="选填联系方式")
    hostUserId: Optional[str] = Field(None, description="用户在目标项目的ID")
    userSource: Optional[str] = Field(None, description="身份识别来源: manual/provider/endpoint/jwt/localstorage/global")
    reporterRole: Optional[str] = Field(None, description="反馈者角色: user/pm/tester，非法值回落 user")
    pickedElement: Optional[Any] = Field(None, description="圈选的目标元素 {tag,text,selector,rect,pageUrl}；非对象一律清洗为空（旧字段，新 SDK 请用 pickedElements）")
    pickedElements: Optional[Any] = Field(None, description="圈选的元素数组(≤5)，逐个清洗；非数组清洗为空")
    fingerprint: Optional[str] = Field(None, description="浏览器指纹")
    pageUrl: Optional[str] = Field(None, description="提交时页面URL")
    pageTitle: Optional[str] = Field(None, description="页面标题")
    userAgent: Optional[str] = Field(None, description="浏览器UA")
    sessionId: Optional[str] = Field(None, description="SDK 页面会话ID（关联会话行为流）")
    screenshot: Optional[str] = Field(None, description="提交瞬间页面截图(dataURL，服务端开关开启时才采集)")
    viewport: Optional[dict] = Field(None, description='{"w":1920,"h":1080}')
    trajectory: Optional[dict] = Field(None, description="最近20s操作轨迹")


def _http(e: WidgetError) -> HTTPException:
    return HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/config")
async def get_widget_config(
    project_key: str = Query(..., alias="project_key"),
    session: Session = Depends(get_session),
):
    """SDK 初始化配置（项目名/类型选项/积分提示），项目停用或不存在报 404/403"""
    project = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == project_key.strip()
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Unknown project key")
    if not project.enabled:
        raise HTTPException(status_code=403, detail="Project disabled")
    return {
        "data": {
            "projectKey": project.project_key,
            "name": project.name,
            "problemTypes": [{"value": t, "label": PROBLEM_TYPE_LABELS[t]} for t in PROBLEM_TYPES],
            "rewardPointsPerFeedback": int(project.reward_points_per_feedback or 0),
            "rewardRequiresUser": bool(project.reward_requires_user),
            "questionEnabled": bool(project.ragflow_chat_id),
            "behaviorEnabled": bool(settings.get("widget.behavior_enabled", False)),
            "screenshotEnabled": bool(settings.get("widget.screenshot_enabled", False)),
            "captureLevel": effective_capture_level(project.capture_level),
        }
    }


@router.post("/feedback")
async def submit_widget_feedback(
    body: WidgetFeedbackSubmitRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
):
    """上报反馈：校验→落库→分诊→发分→outbox；question 类现场调 RAGFlow 回答"""
    try:
        result = submit_feedback(session, body.model_dump(), request)
    except WidgetError as e:
        raise _http(e)

    feedback = result["feedback"]
    project = result["project"]
    reward_event = result["rewardEvent"]

    # 「咨询」类且项目配了 RAGFlow：现场问答（失败降级为普通反馈）
    answer = None
    if feedback.problem_type == "question" and project.ragflow_chat_id:
        try:
            answer = await ask_ragflow(feedback.content, project.ragflow_chat_id)
            feedback.answer_text = answer
            session.commit()
        except RagflowError as e:
            logger.warning(f"[widget] RAGFlow 降级: {e}")
            answer = fallback_answer()
            feedback.answer_text = answer
            session.commit()

    # 投递发奖通知（后台任务，含重试）
    if reward_event is not None:
        background_tasks.add_task(deliver_reward_event, reward_event.event_id)

    balance = None
    if feedback.host_user_id:
        balance = session.query(func.coalesce(func.sum(WidgetPointLedgerModel.points), 0)).filter(
            WidgetPointLedgerModel.project_id == project.id,
            WidgetPointLedgerModel.host_user_id == feedback.host_user_id,
        ).scalar() or 0
        balance = int(balance)

    data = feedback_to_dict(feedback, include_trajectory=True)
    data.pop("adminNote", None)
    return {
        "data": {
            "feedbackId": feedback.id,
            "priority": feedback.priority,
            "hot": bool(feedback.hot),
            "rewardPoints": feedback.reward_points,
            "balance": balance,
            "answer": answer,
            "rewardNotified": reward_event is not None,
            "feedback": data,
        }
    }


class WidgetBehaviorBatchRequest(BaseModel):
    """SDK 会话行为流批量上报"""
    projectKey: str = Field(..., description="项目标识")
    sessionId: str = Field(..., description="SDK 页面会话ID")
    fingerprint: Optional[str] = Field(None, description="浏览器指纹")
    hostUserId: Optional[str] = Field(None, description="识别到的用户ID")
    events: list = Field(..., description="事件数组(≤50条，同轨迹schema)")


@router.post("/behavior")
async def report_behavior(
    body: WidgetBehaviorBatchRequest,
    request: Request,
    session: Session = Depends(get_session),
):
    """会话行为流上报（元素点击/页面/接口/console错误），测试阶段排障与 AI 修复上下文用。
    需服务端 widget.behavior_enabled 开启；限流宽松（指纹/天），单会话容量封顶。"""
    from app.shared.config import settings

    if not settings.get("widget.behavior_enabled", False):
        raise HTTPException(status_code=403, detail="Behavior tracking disabled")
    project = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == body.projectKey.strip()
    ).first()
    if not project or not project.enabled:
        raise HTTPException(status_code=404, detail="Unknown project key")
    _check_origin(project, request)

    # 指纹限流（宽松，行为流是日志性质）
    fp_limit = int(settings.get("widget.behavior_rate_limit_per_day", 1000) or 1000)
    today = _today_start()
    fp = (body.fingerprint or "")[:64] or None
    if fp:
        from app.infrastructure.persistence.models import WidgetBehaviorEventModel
        count = session.query(func.count(WidgetBehaviorEventModel.id)).filter(
            WidgetBehaviorEventModel.fingerprint == fp,
            WidgetBehaviorEventModel.project_id == project.id,
            WidgetBehaviorEventModel.create_date >= today,
        ).scalar() or 0
        if count >= fp_limit:
            raise HTTPException(status_code=429, detail="Behavior rate limited")

    try:
        saved = save_behavior_events(
            session, project, body.events[:50], fp,
            (body.hostUserId or "")[:128] or None,
            body.sessionId.strip()[:64],
            request.client.host if request.client else None,
        )
    except WidgetError as e:
        raise _http(e)
    return {"data": {"saved": saved}}


@router.get("/points")
async def get_widget_points(
    project_key: str = Query(..., alias="project_key"),
    host_user_id: str = Query(..., alias="host_user_id"),
    session: Session = Depends(get_session),
):
    """按 host_user_id 查积分余额（widget 展示用）"""
    try:
        result = get_balance(session, project_key, host_user_id)
    except WidgetError as e:
        raise _http(e)
    return {"data": result}


@router.get("/reward-events")
async def pull_reward_events(
    request: Request,
    project_key: str = Query(..., alias="project_key"),
    since_event_id: Optional[str] = Query(None, alias="since_event_id"),
    limit: int = Query(100, ge=1, le=500),
    session: Session = Depends(get_session),
):
    """目标系统增量对账拉取（兜底补漏，header X-Widget-Project-Secret 鉴权）"""
    project = session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == project_key.strip()
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Unknown project key")
    secret = request.headers.get("x-widget-project-secret", "")
    if not project.reward_callback_secret or secret != project.reward_callback_secret:
        raise HTTPException(status_code=401, detail="Invalid project secret")

    query = session.query(WidgetRewardEventModel).filter(
        WidgetRewardEventModel.project_id == project.id
    )
    if since_event_id:
        anchor = session.query(WidgetRewardEventModel).filter(
            WidgetRewardEventModel.event_id == since_event_id,
            WidgetRewardEventModel.project_id == project.id,
        ).first()
        if anchor and anchor.create_date:
            query = query.filter(WidgetRewardEventModel.create_date > anchor.create_date)
    events = query.order_by(WidgetRewardEventModel.create_date.asc()).limit(limit).all()
    return {
        "data": {
            "projectKey": project.project_key,
            "events": [
                {
                    "eventId": ev.event_id,
                    "eventType": ev.event_type,
                    "feedbackId": ev.feedback_id,
                    "status": ev.status,
                    "payload": ev.payload,
                    "createDate": ev.create_date.isoformat(timespec="seconds") if ev.create_date else None,
                }
                for ev in events
            ],
        }
    }
