"""后台成员账号管理（仅 admin）——用户名/显示名/角色/关联项目/启停/重置密码"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.infrastructure.persistence.database import get_session
from app.infrastructure.persistence.models import WidgetUserModel
from app.interfaces.api.auth import get_current_user, hash_password
from app.shared.utils import generate_id

router = APIRouter(prefix="/widget/users", tags=["反馈插件-用户管理"])

USER_ROLES = ("admin", "pm", "dev", "tester")


def _require_admin(current_user: dict) -> None:
    if current_user.get("role") not in ("admin", "super_admin"):
        raise HTTPException(status_code=403, detail="仅管理员可管理成员账号")


class UserUpsertRequest(BaseModel):
    username: Optional[str] = Field(None, description="登录名（创建必填；更新不可改）")
    password: Optional[str] = Field(None, description="密码（创建必填，≥6位；更新传则重置）")
    displayName: Optional[str] = Field(None, description="显示名")
    role: str = Field("tester", description="admin/pm/dev/tester")
    projectIds: Optional[List[str]] = Field(None, description="关联项目 id 数组；空/不传=全部项目")
    enabled: bool = Field(True)


def _to_dict(u: WidgetUserModel) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "displayName": u.display_name,
        "role": u.role,
        "projectIds": u.project_ids or [],
        "enabled": bool(u.enabled),
        "lastLoginAt": u.last_login_at.isoformat(timespec="seconds") if u.last_login_at else None,
        "createDate": u.create_date.isoformat(timespec="seconds") if u.create_date else None,
    }


@router.get("")
async def list_users(
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_admin(current_user)
    rows = session.query(WidgetUserModel).order_by(WidgetUserModel.create_date.desc()).all()
    return {"data": {"list": [_to_dict(u) for u in rows]}}


@router.post("")
async def create_user(
    body: UserUpsertRequest,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_admin(current_user)
    username = (body.username or "").strip()[:64]
    if not username or not body.password or len(body.password) < 6:
        raise HTTPException(status_code=422, detail="用户名必填，密码至少 6 位")
    if body.role not in USER_ROLES:
        raise HTTPException(status_code=422, detail=f"role 需 {'/'.join(USER_ROLES)}")
    if session.query(WidgetUserModel).filter(WidgetUserModel.username == username).first():
        raise HTTPException(status_code=409, detail=f"用户名已存在: {username}")
    u = WidgetUserModel(
        id=generate_id(),
        username=username,
        password_hash=hash_password(body.password),
        display_name=(body.displayName or "").strip()[:64] or username,
        role=body.role,
        project_ids=[str(p)[:64] for p in (body.projectIds or []) if str(p).strip()] or None,
        enabled=1 if body.enabled else 0,
    )
    session.add(u)
    session.commit()
    return {"data": _to_dict(u)}


@router.put("/{user_id}")
async def update_user(
    user_id: str,
    body: UserUpsertRequest,
    current_user: dict = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    _require_admin(current_user)
    u = session.query(WidgetUserModel).filter(WidgetUserModel.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    if body.role not in USER_ROLES:
        raise HTTPException(status_code=422, detail=f"role 需 {'/'.join(USER_ROLES)}")
    if body.password:
        if len(body.password) < 6:
            raise HTTPException(status_code=422, detail="密码至少 6 位")
        u.password_hash = hash_password(body.password)
    u.display_name = (body.displayName or "").strip()[:64] or u.display_name
    u.role = body.role
    u.project_ids = [str(p)[:64] for p in (body.projectIds or []) if str(p).strip()] or None
    u.enabled = 1 if body.enabled else 0
    session.commit()
    return {"data": _to_dict(u)}
