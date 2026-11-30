"""反馈插件 Widget 奖励投递器 - HMAC 签名 Webhook + 失败重试（outbox 模式）

协议 v1：
  POST {project.reward_callback_url}
  X-Widget-Event: reward.granted
  X-Widget-Timestamp: <unix秒>
  X-Widget-Signature: sha256=HMAC-SHA256(secret, "{timestamp}.{raw_body}")
  body: event.payload（JSON，紧凑序列化）
  目标系统返回 2xx 即成功；失败按 widget.reward_retry_delays 重试后置 failed。
  应用重启时由 recover_pending_events() 补投卡在 pending 的事件（单次尝试）。
"""

import hashlib
import hmac
import asyncio
import json
import time
from typing import Optional, Tuple

import httpx
from loguru import logger

from app.infrastructure.persistence.database import SessionFactory
from app.infrastructure.persistence.models import WidgetProjectModel, WidgetRewardEventModel
from app.shared.config import settings

DEFAULT_RETRY_DELAYS = (60, 300, 1800)


def sign_body(secret: str, timestamp: str, body: str) -> str:
    """sha256=HMAC-SHA256(secret, "{timestamp}.{body}") —— 与目标系统验签约定一致"""
    mac = hmac.new(secret.encode("utf-8"), f"{timestamp}.{body}".encode("utf-8"), hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def serialize_payload(payload: dict) -> str:
    """与签名一致的紧凑序列化（目标系统需用同样的规则重算签名）"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


async def _deliver_once(event_id: str) -> Tuple[bool, Optional[str]]:
    """对单条事件做一次投递尝试（不重试不等待）。返回 (是否成功, 失败原因)。"""
    session = SessionFactory()
    try:
        event = session.query(WidgetRewardEventModel).filter(
            WidgetRewardEventModel.event_id == event_id
        ).first()
        if not event or event.status == "success":
            return True, None
        project = session.query(WidgetProjectModel).filter(
            WidgetProjectModel.id == event.project_id
        ).first()
        if not project or not project.reward_callback_url or not project.reward_callback_secret:
            event.status = "failed"
            event.last_error = "callback_url/secret not configured"
            session.commit()
            return False, event.last_error

        body = serialize_payload(event.payload or {})
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-Widget-Event": event.event_type or "reward.granted",
            "X-Widget-Timestamp": timestamp,
            "X-Widget-Signature": sign_body(project.reward_callback_secret, timestamp, body),
        }
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(project.reward_callback_url, content=body, headers=headers)
            if 200 <= resp.status_code < 300:
                event.status = "success"
                event.attempts = (event.attempts or 0) + 1
                event.last_error = None
                session.commit()
                logger.info(f"[widget] 发奖通知成功 event={event_id} -> {project.reward_callback_url}")
                return True, None
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as e:
            err = f"{type(e).__name__}: {e}"

        event.attempts = (event.attempts or 0) + 1
        event.last_error = err[:500]
        session.commit()
        logger.warning(f"[widget] 发奖通知失败(attempt={event.attempts}) event={event_id}: {err[:200]}")
        return False, err
    finally:
        session.close()


async def deliver_reward_event(event_id: str) -> None:
    """后台任务：投递一条发奖通知（先立即投，失败按配置间隔重试）"""
    delays = settings.get("widget.reward_retry_delays") or list(DEFAULT_RETRY_DELAYS)

    for attempt in range(len(delays) + 1):
        ok, _err = await _deliver_once(event_id)
        if ok:
            return
        if attempt < len(delays):
            await asyncio.sleep(float(delays[attempt]))

    logger.error(f"[widget] 发奖通知最终失败 event={event_id}")


async def recover_pending_events(max_events: int = 50) -> None:
    """启动恢复：补投卡在 pending 的发奖通知（每条只试一次，不阻塞启动）。

    应用崩溃/重启会打断 deliver_reward_event 的重试循环，pending 事件会滞留；
    本函数在 lifespan 启动时由后台任务调用，把遗留 pending 补投一轮。
    """
    session = SessionFactory()
    try:
        events = session.query(WidgetRewardEventModel).filter(
            WidgetRewardEventModel.status == "pending"
        ).order_by(WidgetRewardEventModel.create_date.asc()).limit(max_events).all()
        event_ids = [e.event_id for e in events]
    finally:
        session.close()
    if not event_ids:
        return
    logger.info(f"[widget] 启动恢复：补投 {len(event_ids)} 条 pending 发奖通知")
    for event_id in event_ids:
        try:
            await _deliver_once(event_id)
        except Exception as e:
            logger.warning(f"[widget] 启动恢复单条失败 event={event_id}: {type(e).__name__}: {e}")


async def resend_failed_event(event_id: str) -> bool:
    """后台手动重投：忽略已有 attempts，直接重试一轮"""
    session = SessionFactory()
    try:
        event = session.query(WidgetRewardEventModel).filter(
            WidgetRewardEventModel.event_id == event_id
        ).first()
        if not event:
            return False
        event.status = "pending"
        session.commit()
    finally:
        session.close()
    await deliver_reward_event(event_id)
    return True
