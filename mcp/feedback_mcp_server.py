"""feedback-widget MCP Server（stdio）— 让 ZCode / Claude Code / Codex 直接读写用户反馈

环境变量：
  FEEDBACK_BASE_URL  feedback 服务地址（默认 http://127.0.0.1:8700；跨机用 t/p.widget 域名）
  WIDGET_AGENT_KEY   Agent API 密钥（服务端 .env 的 WIDGET_AGENT_KEY）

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

BASE_URL = os.environ.get("FEEDBACK_BASE_URL", "http://127.0.0.1:8700").rstrip("/")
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
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    problem_type: Optional[str] = None,
    reporter_role: Optional[str] = None,
    ai_acceptance: Optional[str] = None,
    dev_acceptance: Optional[str] = None,
    qa_acceptance: Optional[str] = None,
    priority: Optional[str] = None,
    hot: Optional[bool] = None,
    keyword: Optional[str] = None,
    days: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
) -> str:
    """分页读取用户反馈列表。筛选建议：修 bug 用 priority='P1' 或 hot=True，
    类型 problem_type: bug/experience/suggestion/question/other，
    反馈者角色 reporter_role: user/pm/tester，
    状态 status: pending_fix(待修复)/fixing(修复中)/fixed(修复完)/accepted(验收完)/wontfix/spam，
    验收关 ai/dev/qa_acceptance: pending/passed/failed。
    返回行含 projectKey/projectId，可判断归属项目。"""
    params = {"page": page, "page_size": page_size}
    if project_key:
        params["project_key"] = project_key
    if project_id:
        params["project_id"] = project_id
    if status:
        params["status"] = status
    if problem_type:
        params["problem_type"] = problem_type
    if reporter_role:
        params["reporter_role"] = reporter_role
    if ai_acceptance:
        params["ai_acceptance"] = ai_acceptance
    if dev_acceptance:
        params["dev_acceptance"] = dev_acceptance
    if qa_acceptance:
        params["qa_acceptance"] = qa_acceptance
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
def get_dashboard(project_key: Optional[str] = None, days: int = 30) -> str:
    """看板：状态漏斗(byStatus)/角色×类型矩阵(byRoleType)/三关验收进度(acceptance)/
    Top 反馈者(topReporters)/按日趋势(daily)。定盘子比 get_stats 更全，汇报用。"""
    params = {"days": days}
    if project_key:
        params["project_key"] = project_key
    data = _call("GET", "/api/v1/widget/agent/dashboard", params=params)["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def submit_fix_report(
    feedback_id: str,
    current_story: str,
    root_cause: str,
    expected_stories: list,
    solution: str,
    verified: bool = True,
) -> str:
    """提交修复报告（闭环核心）：修完目标项目代码并自测后调用。
    - current_story: 现状——用户故事口吻描述现在坏成什么样（"作为用户我…但…"）
    - root_cause: 本质原因——代码级根因（文件/函数/逻辑）
    - expected_stories: 未来期望——用户故事版本，1~5 条（剧本要求写满 5 条）
    - solution: 解决方案——改了什么文件什么逻辑、怎么验证的
    - verified: AI 自验结果（跑过测试/构建=True）
    提交后 verified=True 自动置 ai_acceptance=passed 且状态→修复完(fixed)，
    之后等人工开发验收+测试验收全过才自动"验收完"。"""
    body = {
        "currentStory": current_story,
        "rootCause": root_cause,
        "expectedStories": expected_stories,
        "solution": solution,
        "verified": verified,
    }
    data = _call("POST", f"/api/v1/widget/agent/feedbacks/{feedback_id}/fix-report", body=body)["data"]
    return json.dumps({"id": data["id"], "status": data["status"], "aiAcceptance": data["aiAcceptance"],
                       "fixReport": data["fixReport"]}, ensure_ascii=False)


@mcp.tool()
def update_feedback(feedback_id: str, status: Optional[str] = None, admin_note: Optional[str] = None) -> str:
    """回写反馈状态与处理说明。status: pending_fix/fixing/fixed/accepted/wontfix/spam。
    领走开始修 → status='fixing'；修复并自测通过建议改用 submit_fix_report（会自动置 fixed+AI验收）。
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


# ---- AI 一键接入（给其他项目装反馈能力） ----

@mcp.tool()
def list_projects() -> str:
    """列出全部接入项目（projectKey/projectId/captureLevel/enabled + 现成嵌入参数）。
    处理反馈前用它确认项目归属。"""
    data = _call("GET", "/api/v1/widget/agent/projects")["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def create_project(name: str, project_key: Optional[str] = None,
                   allowed_origins: Optional[list] = None,
                   capture_level: Optional[str] = None) -> str:
    """创建新接入项目（需服务端开启 widget.agent_project_write，默认 403）。
    返回 projectKey 与现成嵌入参数；随后用 get_embed_guide 生成对方框架的接入代码。"""
    body = {"name": name}
    if project_key:
        body["projectKey"] = project_key
    if allowed_origins:
        body["allowedOrigins"] = allowed_origins
    if capture_level:
        body["captureLevel"] = capture_level
    data = _call("POST", "/api/v1/widget/agent/projects", body=body)["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def get_embed_guide(project_key: str, framework: str = "html") -> str:
    """生成指定项目、指定框架的一行接入代码（html/next/vite/vue/python）+ 自检 curl。
    建完项目后拿这个给对方项目写代码即可完成接入。"""
    data = _call("GET", "/api/v1/widget/agent/embed-guide",
                 params={"project_key": project_key, "framework": framework})["data"]
    return json.dumps(data, ensure_ascii=False, indent=2)
