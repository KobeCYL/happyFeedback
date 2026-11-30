"""后台登录接口（独立项目自包含版）"""

from fastapi import APIRouter, HTTPException

from .auth import LoginRequest, TokenResponse, create_access_token, verify_admin

router = APIRouter(prefix="/auth", tags=["后台登录"])


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest):
    """管理员登录（账号密码来自 ADMIN_USERNAME / ADMIN_PASSWORD 环境变量）"""
    if not verify_admin(body.username, body.password):
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    return TokenResponse(access_token=create_access_token(body.username), username=body.username)
