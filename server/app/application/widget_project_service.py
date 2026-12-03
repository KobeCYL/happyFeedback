"""项目服务——建项目（AI 与后台共用）/ 嵌入代码生成器（get_embed_guide）"""

import re
import secrets as _secrets
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.application.widget_feedback_service import WidgetError
from app.infrastructure.persistence.models import WidgetProjectModel
from app.shared.utils import generate_id


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "-", str(name).lower()).strip("-_")
    return slug or "project"


def norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "", str(key or "").strip())[:64]


def normalize_origins(origins: Optional[List[str]]) -> Optional[List[str]]:
    return [str(o).strip() for o in (origins or []) if str(o).strip()] or None


def norm_capture_level(value: Optional[str]) -> str:
    level = str(value or "user").strip().lower()
    return level if level in ("user", "test") else "user"


def get_project_by_key(session: Session, project_key: str) -> Optional[WidgetProjectModel]:
    return session.query(WidgetProjectModel).filter(
        WidgetProjectModel.project_key == str(project_key).strip()).first()


def create_project(
    session: Session,
    name: str,
    project_key: Optional[str] = None,
    allowed_origins: Optional[List[str]] = None,
    reward_points_per_feedback: int = 10,
    reward_requires_user: bool = True,
    reward_callback_url: Optional[str] = None,
    reward_callback_secret: Optional[str] = None,
    ragflow_chat_id: Optional[str] = None,
    enabled: bool = True,
    capture_level: Optional[str] = None,
    remark: Optional[str] = None,
) -> WidgetProjectModel:
    """建项目：key 缺省按名称 slugify；重复 409；验签密钥缺省自动生成。"""
    key = norm_key(project_key) or slugify(name)
    if not key:
        raise WidgetError(422, "projectKey 无效")
    if session.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == key).first():
        raise WidgetError(409, f"projectKey 已存在: {key}")
    project = WidgetProjectModel(
        id=generate_id(),
        project_key=key,
        name=str(name).strip()[:128],
        allowed_origins=normalize_origins(allowed_origins),
        reward_points_per_feedback=max(0, int(reward_points_per_feedback or 0)),
        reward_requires_user=1 if reward_requires_user else 0,
        reward_callback_url=(reward_callback_url or "").strip()[:512] or None,
        reward_callback_secret=(reward_callback_secret or "").strip()[:128] or f"whsec_{_secrets.token_hex(16)}",
        ragflow_chat_id=(ragflow_chat_id or "").strip()[:128] or None,
        enabled=1 if enabled else 0,
        capture_level=norm_capture_level(capture_level),
        remark=(remark or "").strip()[:255] or None,
    )
    session.add(project)
    session.commit()
    return project


def project_to_sdk_dict(p: WidgetProjectModel, base_url: str) -> Dict[str, Any]:
    """给 AI 的项目摘要 + 开箱即用的接入参数。"""
    return {
        "id": p.id,
        "projectKey": p.project_key,
        "name": p.name,
        "allowedOrigins": p.allowed_origins or [],
        "captureLevel": getattr(p, "capture_level", None) or "user",
        "enabled": bool(p.enabled),
        "sdkUrl": f"{base_url.rstrip('/')}/widget-sdk/feedback-widget.js",
        "adminEmbed": (
            f'<script src="{base_url.rstrip("/")}/widget-sdk/feedback-widget.js" '
            f'data-project-key="{p.project_key}" defer></script>'
        ),
    }


def render_embed_guide(project_key: str, sdk_url: str, framework: str = "html") -> str:
    """按框架给一行接入代码 + 自检命令。"""
    framework = (framework or "html").strip().lower()
    key = norm_key(project_key) or "my-app"
    if framework in ("next", "nextjs", "react", "tsx"):
        snippet = (
            f'// app/layout.tsx\n'
            f'import Script from "next/script";\n\n'
            f'<Script\n  src="{sdk_url}"\n  strategy="afterInteractive"\n'
            f'  data-project-key="{key}"\n/>'
        )
        where = "放根布局（登录后可用 FeedbackWidget.identify(user.id) 绑定身份拿积分）"
    elif framework in ("vue", "vite", "spa"):
        snippet = (
            f'<!-- index.html（入口 HTML，</body> 前） -->\n'
            f'<script src="{sdk_url}" data-project-key="{key}" defer></script>'
        )
        where = "放 Vite/Vue 的 index.html；SPA 路由切换无需处理（SDK 自动监听 history）"
    elif framework == "python":
        snippet = (
            f'# 任意 HTML 模板（Flask/Django/Jinja2 等）\n'
            f'<script src="{sdk_url}" data-project-key="{key}" defer></script>'
        )
        where = "放进你的页面模板即可"
    else:
        snippet = f'<script src="{sdk_url}" data-project-key="{key}" defer></script>'
        where = "放网页 </body> 前"
    return (
        f"{where}：\n\n{snippet}\n\n"
        f"自检（200=接入成功）：\n"
        f"curl -s '{sdk_url.rsplit('/widget-sdk', 1)[0]}/api/v1/widget/public/config?project_key={key}'\n\n"
        f"常用属性：data-default-role(user/pm/tester) / data-user-endpoint(\"/api/v1/auth/me\" 登录身份自动识别) / "
        f"data-user-keys(你的 token 键名) / data-position(br/bl/tr/tl) / data-accent(主题色)。完整文档见 docs/EMBED.md。"
    )
