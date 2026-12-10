"""HappyFeedback — Sentry 式嵌入式用户反馈插件（前后端一体）

一键部署（docker compose up -d）后：
  - SDK 接入：  <script src="http://host:8700/widget-sdk/feedback-widget.js" data-project-key="xxx"></script>
  - 管理后台：  http://host:8700/admin/
  - 健康检查：  http://host:8700/health
"""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from app.infrastructure.persistence.database import init_database
from app.interfaces.api.router import api_router
from app.shared.config import settings

SDK_DIRECTORY = Path(__file__).resolve().parent.parent / "sdk"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("HappyFeedback starting...")

    try:
        init_database()
        logger.info("Database tables initialized")
    except Exception as e:
        logger.error(f"Database init failed: {e}")
        raise

    # outbox 恢复：补投上次进程中断遗留的 pending 发奖通知
    if settings.get("widget.reward_recovery_enabled", True):
        async def _recover():
            await asyncio.sleep(3)
            try:
                from app.application.widget_reward_dispatcher import recover_pending_events
                await recover_pending_events()
            except Exception as e:
                logger.warning(f"[widget] 启动恢复任务失败: {e}")
        asyncio.create_task(_recover())

    logger.info(f"HappyFeedback ready on :{settings.get('server.port', 8700)}")
    yield
    logger.info("HappyFeedback shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title="HappyFeedback",
        description="Sentry 式嵌入式用户反馈插件（独立开源版）：一行 script 嵌入 + 20s 操作轨迹 + 自动分诊发积分 + 会话行为流 + 截图 + AI 修复闭环",
        version="1.0.0",
        lifespan=lifespan,
    )

    # CORS：默认全开放（SDK 跨站嵌入需要），生产建议收敛到实际域名列表
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.get("server.cors_origins", ["*"]),
        # credentials=True：跨域 sendBeacon（行为流页面隐藏上报）强制 credentials=include，
        # 此时浏览器要求 ACAO 回显具体 Origin 且带 ACAC:true，通配 * 会被拦截。
        # 本服务无 Cookie 会话，公开上报接口开启 credentials 无副作用。
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    app.include_router(api_router)

    # SDK 静态直出（跨站 <script> 引用）
    if SDK_DIRECTORY.exists():
        app.mount("/widget-sdk", StaticFiles(directory=str(SDK_DIRECTORY), html=True), name="widget-sdk")

        @app.middleware("http")
        async def sdk_no_cache(request, call_next):
            """SDK/后台 HTML 禁强缓存：发新版后无需强刷即可拿到（revalidate 304/200）"""
            resp = await call_next(request)
            path = request.url.path
            if path.startswith("/widget-sdk/") and (path.endswith(".js") or path.endswith(".css")):
                resp.headers["Cache-Control"] = "no-cache, must-revalidate"
            elif path == "/admin" or path == "/admin/" or path.startswith("/admin/js/") or path.startswith("/admin/css/"):
                resp.headers["Cache-Control"] = "no-cache, must-revalidate"
            return resp

    # 管理后台静态
    admin_dir = Path(__file__).resolve().parent / "admin-ui"
    if admin_dir.exists():
        app.mount("/admin", StaticFiles(directory=str(admin_dir), html=True), name="admin")

    # 根路径：跳转管理后台（用户直接访问域名时不再看到 404）
    @app.get("/", include_in_schema=False)
    async def root_redirect():
        return RedirectResponse(url="/admin/", status_code=307)

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "service": "happy-feedback"}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.get("server.host", "0.0.0.0"),
        port=int(settings.get("server.port", 8700)),
        reload=False,
    )
