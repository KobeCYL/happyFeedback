"""API 路由汇总（独立项目自包含版）"""

from fastapi import APIRouter

from .auth_controller import router as auth_router
from .widget_public_controller import router as widget_public_router
from .widget_admin_controller import router as widget_admin_router
from .widget_agent_controller import router as widget_agent_router
from .widget_user_controller import router as widget_user_router

api_router = APIRouter(prefix="/api/v1")

# 后台登录（成员账号表 + env 引导账号，JWT）
api_router.include_router(auth_router)

# 公开接口（SDK 上报，Origin 白名单 + 限流防护）
api_router.include_router(widget_public_router)

# 后台管理接口（JWT，角色矩阵）
api_router.include_router(widget_admin_router)

# AI Agent 接口（X-Widget-Agent-Key，供 ZCode/Claude Code/Codex 经 MCP 使用）
api_router.include_router(widget_agent_router)

# 后台成员账号管理（仅 admin）
api_router.include_router(widget_user_router)
