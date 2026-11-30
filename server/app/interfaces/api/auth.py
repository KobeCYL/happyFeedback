"""极简后台鉴权（独立项目自包含版）—— 单管理员账号 + JWT。

ADMIN_USERNAME / ADMIN_PASSWORD 环境变量配置（默认 admin / admin123，部署后务必修改）。
widget_admin_controller 依赖 get_current_user；widget_agent_controller 走独立 agent_key，不经过本文件。
"""

import os
from datetime import datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

JWT_SECRET = os.environ.get("ADMIN_JWT_SECRET", "feedback-widget-oss-secret-change-in-production")
JWT_ALGO = os.environ.get("ADMIN_JWT_ALGORITHM", "HS256")
JWT_EXPIRE_MINUTES = int(os.environ.get("ADMIN_JWT_EXPIRE_MINUTES", "1440") or 1440)

_cached_password_hash = {"hash": None, "plain": None}


def verify_admin(username: str, password: str) -> bool:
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


def create_access_token(username: str) -> str:
    expire = datetime.utcnow() + timedelta(minutes=JWT_EXPIRE_MINUTES)
    return jwt.encode(
        {"sub": username, "role": "super_admin", "exp": expire},
        JWT_SECRET, algorithm=JWT_ALGO,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    """依赖注入：校验 JWT，返回与主项目兼容的 ctx（role 固定 super_admin）"""
    token = credentials.credentials
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        username = payload.get("sub")
        if not username:
            raise HTTPException(status_code=401, detail="无效的认证凭证")
        return {"username": username, "role": payload.get("role") or "super_admin"}
    except JWTError:
        raise HTTPException(status_code=401, detail="无效的认证凭证")
