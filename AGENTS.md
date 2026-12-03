# AGENTS.md — 给 AI 助手的快速上手说明书（ZCode / Claude Code / Cursor / Codex 自动加载）

**一句话**：Sentry 式嵌入式用户反馈系统。一行 `<script>` 在任意网站挂出 💬 悬浮球；用户带**身份**（👤用户/🧭产品/🧪测试）、**圈选元素**（连续多选≤5，锚定 tag/text/selector/rect百分比）、**证据**（20s 轨迹/行为流/截图）提交；服务端清洗→分诊 P1~P4→积分账本→HMAC Webhook 发奖；AI 经 MCP 读反馈拿 selector 直接修 bug。

## 仓库地图

```
sdk/feedback-widget.js      # SDK 单文件零依赖（Shadow DOM）。改完即生效（容器 bind mount 热更新，无需重建镜像）
sdk/demo.html               # 演示页：/widget-sdk/demo.html?key=demo
server/app/
  interfaces/api/           # FastAPI 路由：widget_public_controller(SDK上报) / widget_admin(后台JWT) / widget_agent(MCP用,X-Widget-Agent-Key)
  application/              # 业务：widget_feedback_service(核心清洗+分诊+积分) / reward_dispatcher(webhook outbox) / ragflow_client(咨询自动答)
  infrastructure/persistence/  # models.py(SQLAlchemy表) + database.py(建表+旧库补列迁移_ensure_legacy_columns)
  admin-ui/                 # 管理后台（原生 JS SPA，热更新）。js/pages/widget-feedbacks.js=反馈列表/详情
  shared/config.py          # settings：.env + config.yaml 的 widget.* 项
server/tests/test_widget_feedback.py  # 全部单测（45 用例，文件型 SQLite，含安全/并发/限流/闭环/E2E mock）
mcp/feedback_mcp_server.py  # MCP server（list/get/stats/update/export 五工具），接 ZCode/Claude Code
tools/mock_reward_receiver.py  # Webhook 验签示例（目标系统怎么幂等入账）
docker-compose.yml          # db(mysql:8) + server(:8700)；数据卷 external 复用
docs/EMBED.md               # 人类版 5 分钟接入文档（属性表/框架示例/Webhook 协议）
```

## 30 秒跑起来

```bash
cp .env.example .env && docker compose up -d
# 后台 http://localhost:8700/admin/  （账号密码=.env 的 ADMIN_USERNAME/PASSWORD，默认 admin/admin123）
# 演示 http://localhost:8700/widget-sdk/demo.html?key=demo  （demo 项目首次需在后台「项目管理」建好）
```

纯本地无 Docker：`cd server && DATABASE_URL=sqlite:///data/feedback_widget.db uvicorn app.main:app --port 8700`

## 给目标网站接入（就一行）

```html
<script src="https://你的域名:8700/widget-sdk/feedback-widget.js"
        data-project-key="my-app" defer></script>
```
常用属性：`data-default-role`(user/pm/tester) / `data-user-endpoint`(同域识别登录身份) / `data-user-keys`(localStorage token 键) / `data-position`(br/bl/tr/tl) / `data-accent`(主题色) / `data-behavior`、`data-screenshot`(on/off/auto)。
运行时 API：`FeedbackWidget.open() / identify(userId) / setRole('pm') / pickElement() / getPickedElements()`；提交成功派发 `feedbackwidget:submitted` 事件。

## HTTP API 速查（curl）

```bash
# SDK 上报（公开）。字段：projectKey/problemType(bug|experience|suggestion|question|other)/content/
#   reporterRole/pickedElements[{tag,text,selector,rect{x,y,w,h百分比},pageUrl}]/trajectory/screenshot/sessionId/fingerprint…
curl -X POST http://localhost:8700/api/v1/widget/public/feedback -H 'Content-Type: application/json' \
  -d '{"projectKey":"demo","problemType":"bug","content":"按钮点不动"}'
# 后台登录（JWT）→ /api/v1/widget/projects、/api/v1/widget/feedbacks?reporter_role=pm 等
curl -X POST http://localhost:8700/api/v1/widget/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin123"}'
# Agent 接口（MCP 同源）：header X-Widget-Agent-Key: <.env 的 WIDGET_AGENT_KEY>
curl -H "X-Widget-Agent-Key: wak_YOUR_AGENT_KEY" 'http://localhost:8700/api/v1/widget/agent/feedbacks?project_key=demo&status=pending'
```

## 数据模型（models.py，表前缀 widget_）

- `widget_project`：project_key、allowed_origins、reward_points_per_feedback、reward_callback_url、ragflow_chat_id、enabled
- `widget_feedback`：content、reporter_role、**picked_elements**(JSON 数组≤5；picked_element 旧字段=第一个)、trajectory_json、screenshot、session_id、status(pending/triaged/resolved/wontfix/spam)、priority(P1~P4)、hot、admin_note（AI 回写自动带 `[agent]` 前缀）
- `widget_point_ledger`：积分流水（MySQL GET_LOCK 串行，balance_after 严格单调）
- `widget_reward_event`：Webhook outbox（失败重试+启动补投，按 eventId 幂等）

## 测试

```bash
cd server && python -m pytest tests/test_widget_feedback.py -q   # 30 passed 即绿
```
新增功能必须补测试（模式：类内 self.client.post 打 API + 断言响应/DB）。当前 46 passed 为绿色基线。

## 常见改造攻略

- **改 SDK / admin-ui**：直接改文件，容器是 bind mount（`./sdk:/app/sdk`、`./server/app/admin-ui:/app/app/admin-ui`），刷新页面即生效；浏览器需 Ctrl+F5 清缓存。
- **改 Python 后端**：`docker compose build server && docker compose up -d`。已有旧库会由 `_ensure_schema()`（双引擎通用补列）+ `_migrate_status_values()`（状态迁移）自动兼容。
- **加反馈字段**：五处联动——① models.py 列 ② database.py 补列 ③ service `_sanitize_*` 清洗 + `feedback_to_dict` 输出 ④ controller Request 声明（pydantic 会静默丢弃未声明字段！） ⑤ admin-ui widget-feedbacks.js 展示。SDK 侧同步 payload。
- **新站点接入**：后台建项目（key+来源白名单）→ 对方页面加 script → 若要发奖，配 reward_callback_url 并给对方 `tools/mock_reward_receiver.py` 当参考。AI 全自动路径：MCP `create_project`（需 widget.agent_project_write=true）→ `get_embed_guide` 按框架给一行代码 → curl config 自检（剧本 skills/happyfeedback-onboard/SKILL.md）。
- **安全红线**：所有 SDK 上来的字段必须白名单+截断清洗（rect 只放行 `^\d{1,3}(\.\d{1,2})?%$`）；真实 agent_key/whsec/JWT secret 只放 `.env`（已 gitignore），公开文件只允许占位符。

## 环境变量（.env）

`MYSQL_ROOT_PASSWORD` / `WIDGET_PORT`(8700) / `ADMIN_USERNAME` / `ADMIN_PASSWORD` / `ADMIN_JWT_SECRET` / ``WIDGET_AGENT_KEY`（MCP 鉴权）/ `WIDGET_AGENT_PROJECT_WRITE`（AI 建项目开关，默认关）/ `WIDGET_CAPTURE_MAX_LEVEL`（采集级别上限 user/test）/ `WIDGET_BEHAVIOR_ENABLED`、`WIDGET_SCREENSHOT_ENABLED`（生产关）/ `WIDGET_RAGFLOW_BASE_URL`、`WIDGET_RAGFLOW_API_KEY`（咨询自动答，不配则降级人工）。

## 部署

生产迁移按 `DEPLOY-CHECKLIST.md`：换 agent_key → 重播项目 → 域名切换 → 行为流/截图开关关闭。数据保留用 external volume 复用旧卷。
