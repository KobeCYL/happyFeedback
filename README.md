# HappyFeedback 💬

Sentry 式嵌入式用户反馈插件（前后端一体，MIT）—— 一行 `<script>` 嵌入任意网站。

- **谁在说**：反馈者身份 👤用户 / 🧭产品 / 🧪测试，后台按角色分诊治理
- **对着哪个元素说**：🎯 页面圈选，**连续多选**（≤5 个）：悬停高亮→逐个点击锚定 tag/文案/selector/位置，Esc/✓ 完成
- **带着什么证据**：20s 操作轨迹、接口报错片段、会话行为流、提交瞬间截图
- 规则分诊 P1~P4、高频 hot、积分账本、签名 Webhook 发奖
- AI（ZCode / Claude Code / Codex）经 MCP 读反馈（含圈选 selector）直接定位修复

```
用户点悬浮球 → 选类型(Bug/建议/体验/咨询) → 写一句话 → 提交
   ├─ 自动附带最近 20s 操作轨迹（点了什么按钮 → 哪个接口 500 → console 报错）
   ├─ 测试阶段可自动截图 + 持续行为流（完整操作历史）
   ├─ 自动识别登录身份（JWT/端点/全局变量，无需接线）→ 积分记到人头上
   ├─ 规则分诊：bug→P1 │ 体验→P2 │ 建议→P3 │ 咨询→P4；高频问题自动 hot 置顶
   └─ 签名 Webhook 通知目标系统发奖（按 eventId 幂等，失败重试+启动恢复+增量对账）
```

**[→ 完整接入文档 docs/EMBED.md（5 分钟接入 + 属性表 + 框架示例）](docs/EMBED.md)**

## 🖼️ 一图看懂 & 真实截图

**交互架构图**

![architecture](docs/images/architecture.svg)

**元素圈选交互（真实录屏 GIF）**——选身份 → 🎯悬停高亮 → 连续圈选 2 个元素（虚线常驻框 + 2/5 计数条）→ Esc 完成带 chips 回面板 → 后台双元素卡片：

![demo](docs/images/demo-element-picker.gif)

| 管理后台登录 | 反馈列表（角色列 + 🎯标记） | 详情·圈选元素卡片 |
|---|---|---|
| ![login](docs/images/01-login.png) | ![list](docs/images/02-admin-list.png) | ![detail](docs/images/03-detail-element.png) |

| 面板·身份与圈选 | 圈选中·高亮提示 | 已锚定元素 | 提交成功 |
|---|---|---|---|
| ![panel](docs/images/04-panel-roles.png) | ![pick](docs/images/05-pick-highlight.png) | ![chip](docs/images/06-picked-chip.png) | ![done](docs/images/07-submitted.png) |


## 快速开始

```bash
cp .env.example .env        # 改 ADMIN_PASSWORD / ADMIN_JWT_SECRET
docker compose up -d
# 打开 http://localhost:8700/admin/ （admin / admin123，务必改密）
```

管理后台「项目管理」新建项目（如 `my-app`），拿到项目 key，然后在你的网页里加一行：

```html
<script src="http://localhost:8700/widget-sdk/feedback-widget.js"
        data-project-key="my-app" defer></script>
```

登录用户身份自动识别（零接线）：SDK 自动探测 localStorage 里的 JWT/用户对象；
有标准用户端点的项目加一个属性即可：`data-user-endpoint="/api/v1/auth/me"`。

本地试用不想起 MySQL？后端支持 SQLite：

```bash
cd server && pip install -r requirements.txt
WIDGET_SCREENSHOT_ENABLED=true uvicorn app.main:app --port 8700
```

## 功能一览

| 能力 | 说明 |
|---|---|
| 20s 操作轨迹 | 点击(元素+视口坐标)/页面路由/接口调用(失败含响应片段,脱敏)/JS异常/console.error |
| 会话行为流 | 测试阶段可开启持续上报，完整还原"用户从进来到提交反馈做了什么" |
| 自动截图 | 测试阶段提交反馈瞬间自动截图，后台详情直接看图复现 |
| 元素圈选 | 🎯 连续多选（≤5）：悬停高亮→点击锚定，已选挂虚线框+计数条，查重护栏；后台详情逐元素卡片（1/2、2/2） |
| 用户识别 | identify() > 宿主函数 > /auth/me 端点 > localStorage JWT > 全局变量，来源入库可追溯 |
| 积分账本 | GET_LOCK 串行化，balance_after 严格单调；200 并发实测零错账 |
| 奖励 Webhook | HMAC-SHA256 签名，目标系统按 eventId 幂等入账；失败重试 + 启动补投 + 增量对账拉取 |
| 分诊 | 类型→P1~P4；同(项目+类型+页面)≥5条自动 hot 升级；后台可人工覆盖 |
| 咨询自动答 | 配 RAGFlow 后「咨询」类秒回知识库答案；未配自动降级人工 |
| AI 修复闭环 | MCP server（5 工具）+ 修复剧本；AI 读轨迹/行为流定位代码，修复后回写 resolved |
| 隐私红线 | 不采集输入框内容/请求体；响应片段脱敏截断；坐标只收百分比格式 |

## AI 修复闭环

1. `.env` 设置 `WIDGET_AGENT_KEY=<随机长串>`
2. MCP 配置加入你的编程器（ZCode/Claude Code/Codex 通用 stdio）：

```json
{
  "mcpServers": {
    "feedback-widget": {
      "command": "python",
      "args": ["/path/to/happyFeedback/mcp/feedback_mcp_server.py"],
      "env": { "FEEDBACK_BASE_URL": "http://localhost:8700", "WIDGET_AGENT_KEY": "<key>" }
    }
  }
}
```

3. 对 AI 说"处理 my-app 的 P1 反馈"——它按 `skills/feedback-triage/SKILL.md` 剧本批量拉取、
   读轨迹与行为流定位代码、修复验证后回写 `resolved`。

## 奖励回调协议 v1

```
POST {project.reward_callback_url}
X-Widget-Event: reward.granted
X-Widget-Timestamp: <unix秒>
X-Widget-Signature: sha256=HMAC-SHA256(secret, "{timestamp}.{raw_body}")

{"event":"reward.granted","eventId":"...","projectKey":"my-app","feedbackId":"...",
 "points":10,"priority":"P1","problemType":"bug",
 "user":{"hostUserId":"u_1001","fingerprint":"fp_x","contact":null},"createdAt":"..."}
```

目标系统按 `eventId` 幂等入账；对账兜底：
`GET /api/v1/widget/public/reward-events?project_key=&since_event_id=`（header `X-Widget-Project-Secret`）。
Python/FastAPI 验签示例见 `tools/mock_reward_receiver.py`。

## 文档索引

- SDK 属性与身份识别：本文件下方「SDK 配置」
- 测试报告：`TEST-REPORT.md`（历史阶段报告；当前 45 自动化用例见 `server/tests/`）
- 抽取自宿主项目的说明：`EXTRACTION-GUIDE.md`
- 部署到已有环境：`DEPLOY-CHECKLIST.md`

## SDK 配置

| 属性 | 说明 | 默认 |
|---|---|---|
| `data-project-key` | 项目标识 | 必填 |
| `data-user-endpoint` | 同域用户端点（GET）识别登录身份 | 自动探测 |
| `data-user-provider` | 宿主函数（`window.getCurrentUser`） | 自动探测 |
| `data-position` / `data-accent` | 悬浮球位置/主题色 | br / #4f7cff |
| `data-behavior` | 会话行为流 on/off/auto（auto 跟随服务端开关） | auto |
| `data-screenshot` | 自动截图 on/off/auto | auto |

运行时 API：`FeedbackWidget.open()/close()/identify(id)/setUserProvider(fn)/setContact(c)/pickElement()/getPickedElements()/destroy()`
事件：`window.addEventListener('feedbackwidget:submitted', e => e.detail)`

## 给 AI 看的版本

`AGENTS.md`（仓库根）是面向 AI 助手的高密度说明书：仓库地图 / 30 秒跑起来 / API curl 速查 / 数据模型 / 常见改造攻略。ZCode / Claude Code / Cursor / Codex 会自动加载。

## License

MIT
