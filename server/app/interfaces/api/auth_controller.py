"""后台登录接口——成员账号表优先，env 引导账号回落；/auth/me 返回当前用户"""

from fastapi import APIRouter, Depends, HTTPException

from app.infrastructure.persistence.database import get_session
from sqlalchemy.orm import Session

from .auth import (
    LoginRequest,
    TokenResponse,
    create_access_token,
    get_current_user,
    verify_admin,
    verify_user,
)

router = APIRouter(prefix="/auth", tags=["后台登录"])


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: Session = Depends(get_session)):
    """登录：先查 widget_user 成员账号（角色/范围入 JWT），失败回落 env 引导管理员"""
    user = verify_user(body.username, body.password)
    if user:
        return TokenResponse(
            access_token=create_access_token(user["username"], user["role"], user["uid"], user["project_ids"]),
            username=user["username"],
            role=user["role"],
        )
    if verify_admin(body.username, body.password):
        return TokenResponse(access_token=create_access_token(body.username), username=body.username)
    raise HTTPException(status_code=401, detail="用户名或密码错误")


@router.get("/me")
async def me(current_user: dict = Depends(get_current_user)):
    """当前登录用户（uid/角色/项目范围）"""
    return {"data": current_user}
