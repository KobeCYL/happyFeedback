"""后台鉴权——成员账号表（widget_user）优先，env 引导账号回落；JWT 带 uid/role/scope。

角色词表：admin(管理员)/pm(产品)/dev(开发)/tester(测试)；旧 token 的 super_admin 一律按 admin 处理。
project_ids（JWT scope）：空=全部项目；非空=只可见/操作关联项目。
widget_agent_controller 走独立 agent_key，不经过本文件。
"""

import os
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel

from app.infrastructure.persistence.database import SessionFactory
from app.infrastructure.persistence.models import WidgetUserModel

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

JWT_SECRET = os.environ.get("ADMIN_JWT_SECRET", "feedback-widget-oss-secret-change-in-production")
JWT_ALGO = os.environ.get("ADMIN_JWT_ALGORITHM", "HS256")
JWT_EXPIRE_MINUTES = int(os.environ.get("ADMIN_JWT_EXPIRE_MINUTES", "1440") or 1440)

ADMIN_ROLES = ("admin", "super_admin")  # super_admin = 旧版单账号 token 的角色，视同 admin
ALL_ADMIN_ROLES = ("admin", "pm", "dev", "tester", "super_admin")
_cached_password_hash = {"hash": None, "plain": None}


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_user(username: str, password: str) -> Optional[dict]:
    """成员账号表校验（enabled=1）；成功返回 {uid, username, role, project_ids}。"""
    s = SessionFactory()
    try:
        u = s.query(WidgetUserModel).filter(
            WidgetUserModel.username == username.strip(),
            WidgetUserModel.enabled == 1,
        ).first()
        if u and u.password_hash and pwd_context.verify(password, u.password_hash):
            u.last_login_at = datetime.now()
            s.commit()
            return {"uid": u.id, "username": u.username, "role": u.role or "tester",
                    "project_ids": u.project_ids or [], "display_name": u.display_name}
        return None
    finally:
        s.close()


def verify_admin(username: str, password: str) -> bool:
    """env 引导账号（ADMIN_USERNAME/PASSWORD）——首次部署/找回入口。"""
    expected_user = os.environ.get("ADMIN_USERNAME", "admin")
    expected_pwd = os.environ.get("ADMIN_PASSWORD", "admin123")
    if username != expected_user:
        return False
    # 密码哈希缓存（首次校验后复用，避免每次 bcrypt 重算）
    if _cached_password_hash["hash"] is None or _cached_password_hash["plain"] != expected_pwd:
        _cached_password_hash["hash"] = pwd_context.hash(expected_pwd)
        _cached_password_hash["plain"] = expected_pwd
    return pwd_context.verify(password, _cached_password_hash["hash"])


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str = "super_admin"


def create_access_token(username: str, role: str = "super_admin", uid: str = "",
                        project_ids: Optional[list] = None) -> str:
    expire = datetime.utcnow() + timedelta(minutes=JWT_EXPIRE_MINUTES)
    return jwt.encode(
        {"sub": username, "role": role, "uid": uid or "", "project_ids": project_ids or [],
         "exp": expire},
        JWT_SECRET, algorithm=JWT_ALGO,
    )


def normalize_role(role: Optional[str]) -> str:
    role = (role or "").strip()
    return "admin" if role in ADMIN_ROLES else (role if role in ALL_ADMIN_ROLES else "tester")


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> dict:
    """依赖注入：校验 JWT → {uid, username, role, project_ids}。旧 token（仅 sub/role）兼容为 admin/全范围。"""
    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        username = payload.get("sub")
        if not username:
            raise HTTPException(status_code=401, detail="无效的认证凭证")
        role = payload.get("role") or "super_admin"
        if role == "super_admin":  # 旧版单账号 token
            return {"uid": payload.get("uid") or "", "username": username,
                    "role": "admin", "project_ids": [], "display_name": username}
        return {"uid": payload.get("uid") or "", "username": username,
                "role": normalize_role(role),
                "project_ids": payload.get("project_ids") or [],
                "display_name": username}
    except JWTError:
        raise HTTPException(status_code=401, detail="无效的认证凭证")
