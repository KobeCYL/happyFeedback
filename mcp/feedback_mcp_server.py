"""feedback-widget MCP Server（stdio）— 让 ZCode / Claude Code / Codex 直接读写用户反馈

环境变量：
  FEEDBACK_BASE_URL  feedback 服务地址（默认 http://127.0.0.1:8007，跨机用 t/p.feedback 域名）
  WIDGET_AGENT_KEY   Agent API 密钥（feedback-backend config.yaml widget.agent_key）

MCP 配置示例：
  {
    "mcpServers": {
      "feedback-widget": {
        "command": "python",
        "args": [".../main/feedback-widget/mcp/feedback_mcp_server.py"],
        "env": {"FEEDBACK_BASE_URL": "https://t.feedback.new123.vip:8443",
                "WIDGET_AGENT_KEY": "<agent_key>"}
      }
    }
  }
"""

import json
import os
from typing import Any, Optional

import httpx
try:
    # mcp 1.x：FastMCP
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp 2.x 把 FastMCP 改名为 MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP

BASE_URL = os.environ.get("FEEDBACK_BASE_URL", "http://127.0.0.1:8007").rstrip("/")
AGENT_KEY = os.environ.get("WIDGET_AGENT_KEY", "")

mcp = FastMCP("feedback-widget")


def _call(method: str, path: str, params: Optional[dict] = None, body: Optional[dict] = None) -> Any:
    headers = {"X-Widget-Agent-Key": AGENT_KEY} if AGENT_KEY else {}
    resp = httpx.request(
        method, f"{BASE_URL}{path}", params=params, json=body,
        headers=headers, timeout=30,
    )
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text[:200])
        except Exception:
            detail = resp.text[:200]
        raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
    if resp.headers.get("content-type", "").startswith("application/json"):
        return resp.json()
    return resp.text


@mcp.tool()
def list_feedbacks(
    project_key: Optional[str] = None,
    status: Optional[str] = None,
    problem_type: Optional[str] = None,
    priority: Optional[str] = None,
    hot: Optional[bool] = None,
    keyword: Optional[str] = None,
    days: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
) -> str:
    """分页读取用户反馈列表。筛选建议：修 bug 用 priority='P1' 或 hot=True，
    类型 problem_type: bug/experience/suggestion/question/other，
    状态 status: pending_fix(待修复)/fixing(修复中)/fixed(修复完)/accepted(验收完)/wontfix/spam。"""
    params = {"page": page, "page_size": page_size}
    if project_key:
        params["project_key"] = project_key
    if status:
        params["status"] = status
    if problem_type:
        params["problem_type"] = problem_type
    if priority:
        params["priority"] = priority
    if hot is not None:
        params["hot"] = 1 if hot else 0
    if keyword:
        params["keyword"] = keyword
    if days:
        params["days"] = days
    data = _call("GET", "/api/v1/widget/agent/feedbacks", params=params)["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def get_feedback(feedback_id: str) -> str:
    """读取单条反馈详情，含最近20秒操作轨迹（点击了什么按钮/哪个接口失败/JS报错）——
    这是定位问题最关键的信息，修复前必读。"""
    data = _call("GET", f"/api/v1/widget/agent/feedbacks/{feedback_id}")["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def get_stats(project_key: Optional[str] = None, days: int = 7) -> str:
    """统计：类型分布/优先级分布/高频问题榜(topIssues 含 count/hot/sampleIds)。
    修 bug 前先看这个，高频问题优先干。"""
    params = {"days": days}
    if project_key:
        params["project_key"] = project_key
    data = _call("GET", "/api/v1/widget/agent/stats", params=params)["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def update_feedback(feedback_id: str, status: Optional[str] = None, admin_note: Optional[str] = None) -> str:
    """回写反馈状态与处理说明。status: pending_fix/fixing/fixed/accepted/wontfix/spam。
    领走开始修 → status='fixing'；修复并自测通过 → status='fixed'，admin_note 写清改了什么（自动加 [agent] 前缀留痕）。
    注意：'accepted'(验收完) 与人工验收由后台完成，AI 最多标到 'fixed'。
    定位不了或需要产品决策 → status='pending_fix' 保持待修复，note 说明原因。"""
    body: dict = {}
    if status:
        body["status"] = status
    if admin_note:
        body["adminNote"] = admin_note
    data = _call("PATCH", f"/api/v1/widget/agent/feedbacks/{feedback_id}", body=body)["data"]
    return json.dumps({"id": data["id"], "status": data["status"], "adminNote": data["adminNote"]},
                      ensure_ascii=False)


@mcp.tool()
def export_feedbacks(
    project_key: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    hot: Optional[bool] = None,
    days: Optional[int] = None,
    page_size: int = 200,
) -> str:
    """批量导出 JSONL（每行一条完整反馈含轨迹），适合批量分析/喂给 AI。"""
    params: dict = {"page_size": page_size}
    if project_key:
        params["project_key"] = project_key
    if status:
        params["status"] = status
    if priority:
        params["priority"] = priority
    if hot is not None:
        params["hot"] = 1 if hot else 0
    if days:
        params["days"] = days
    text = _call("GET", "/api/v1/widget/agent/export", params=params)
    return text if isinstance(text, str) else str(text)


if __name__ == "__main__":
    mcp.run()
