"""反馈插件 Widget RAGFlow 客户端 - 「使用咨询」类反馈直接调知识库问答

配置（config.yaml 或 FEEDBACK_ 环境变量覆盖）：
  widget.ragflow_base_url  如 http://127.0.0.1:80（t.rag）
  widget.ragflow_api_key   RAGFlow 后台生成的 API Key
项目级：widget_project.ragflow_chat_id 指定该项目用的问答助手

接口：POST {base}/api/v1/chats/{chat_id}/completions
  body: {"messages": [{"role": "user", "content": "..."}], "stream": false}
  resp: {"code": 0, "data": {"answer": "..."}}
异常一律抛 RagflowError，由调用方降级为普通反馈。
"""

from typing import Optional

import httpx
from loguru import logger

from app.shared.config import settings


class RagflowError(Exception):
    pass


async def ask_ragflow(question: str, chat_id: Optional[str] = None) -> str:
    """向 RAGFlow 提问，返回答案文本；失败抛 RagflowError"""
    base = str(settings.get("widget.ragflow_base_url") or "").strip().rstrip("/")
    api_key = str(settings.get("widget.ragflow_api_key") or "").strip()
    if not base or not api_key:
        raise RagflowError("RAGFlow not configured (widget.ragflow_base_url / widget.ragflow_api_key)")
    if not chat_id:
        raise RagflowError("RAGFlow chat_id not configured for this project")

    url = f"{base}/api/v1/chats/{chat_id}/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    body = {
        "messages": [{"role": "user", "content": question[:1000]}],
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, json=body, headers=headers)
        if resp.status_code != 200:
            raise RagflowError(f"RAGFlow HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        if isinstance(data, dict) and data.get("code") == 0:
            answer = (data.get("data") or {}).get("answer")
            if answer:
                return str(answer)
        raise RagflowError(f"RAGFlow bad response: {str(data)[:200]}")
    except RagflowError:
        raise
    except Exception as e:
        raise RagflowError(f"{type(e).__name__}: {e}")


def ragflow_enabled() -> bool:
    return bool(
        str(settings.get("widget.ragflow_base_url") or "").strip()
        and str(settings.get("widget.ragflow_api_key") or "").strip()
    )


def fallback_answer() -> str:
    return "已收到你的问题，暂时无法自动解答，我们会人工回复你。"
