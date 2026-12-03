> ⚠️ 历史文档：从主仓库抽取该模块时的方案记录。

# EXTRACTION-GUIDE — 剥离为独立开源项目指南

> 本模块从第一天起就按"可整体抽出"设计。本文回答两件事：抽出要搬什么、哪些耦合点要替换。
> 结论：**核心代码零改动可搬**，需要替换的是 4 类基础设施注入点，约 1~2 天工作量可成一个独立 FastAPI 项目；做成开箱即用的开源产品（含独立 admin 壳）再加 1~2 天。

## 一、抽取物清单（拷走即可用）

```
独立项目建议结构            现在的位置
─────────────────────     ─────────────────────────────────────────────
sdk/feedback-widget.js ←  main/feedback-widget/widget/feedback-widget.js（单文件零依赖，原样拷走）
sdk/demo.html          ←  main/feedback-widget/widget/demo.html
docs/（README/协议/    ←  main/feedback-widget/README.md（协议规范 v1 与实现无关，原样可用）
  测试报告/部署清单）        TEST-REPORT.md / DEPLOY-CHECKLIST.md
tools/mock_receiver    ←  main/feedback-widget/examples/mock_reward_receiver.py
tools/load_test        ←  main/feedback-widget/examples/load_test.py
mcp/                   ←  main/feedback-widget/mcp/（stdio MCP server + 配置片段，原样可用）
skills/                ←  main/feedback-widget/skills/feedback-triage/SKILL.md
backend/app/           ←  main/feedback-backend/app/ 下 widget_* 前缀文件（见第二节，替换注入点后即用）
backend/admin-ui/      ←  widget-feedbacks.js 页面本体可直接搬；登录壳需自建（见第三节）
```

## 二、后端文件与耦合点（唯一需要动代码的地方）

### 搬走的文件（11 个，协议与逻辑零改动）

| 文件 | 内容 |
|---|---|
| `app/application/widget_feedback_service.py` | 提交校验/轨迹清洗/分诊/积分(GET_LOCK)/查询统计 |
| `app/application/widget_reward_dispatcher.py` | HMAC 签名投递 + 重试 + 启动恢复 |
| `app/application/widget_ragflow_client.py` | RAGFlow 问答 + 降级 |
| `app/interfaces/api/widget_public_controller.py` | SDK 公开 4 端点 |
| `app/interfaces/api/widget_admin_controller.py` | 后台管理（JWT） |
| `app/interfaces/api/widget_agent_controller.py` | AI Agent API（X-Widget-Agent-Key） |
| `app/infrastructure/persistence/models.py` 中 **widget_ 开头的 4 个 Model 类**（集中一段，直接剪切） | 4 张表 |
| `tests/test_widget_feedback.py` | 24 用例（改掉 2 处注入即可跑） |
| `main/feedback-h5/start.py` 的 `widget_static_handler` 函数（约 30 行） | SDK 静态直出 |

### 需替换的 4 类基础设施注入点

| # | 耦合点 | 现状 | 剥离做法 |
|---|---|---|---|
| 1 | **配置**：`settings.get("widget.*")`（agent_key/热阈值/限流/RAGFlow/重试间隔） | feedback 系统的 config.yaml | 独立项目换成 pydantic-settings + 环境变量，**把 `settings.get(...)` 全局替换为自实现同签名函数即可，逻辑零改动** |
| 2 | **数据库**：`database.py` 的 `Base/engine/get_session/SessionFactory` + `_award_points` 里 `from ...database import engine` | 共享 feedback_db | 新项目自带 engine（MySQL 或降级 SQLite/Postgres），import 路径一换即可；4 张表 `create_all` 自动建 |
| 3 | **ID 生成**：`generate_id()` | shared/utils | 抄一份 uuid4.hex 实现（10 行） |
| 4 | **后台鉴权**：`get_current_user`（admin 控制器依赖注入） | feedback 系统的 JWT + admin_user 表 | 独立项目自带一个极简 admin（单账号 JWT 即可，agent 控制器**不依赖它**可原样搬） |

> 与业务系统的耦合为零：widget 模块**从不 import** feedback 业务（store/brand/crm/feedback_record），
> 反向也不被依赖。表独立、API 前缀独立（`/api/v1/widget/*`）、静态路径独立（`/widget-sdk/*`）。

## 三、admin 管理壳

`widget-feedbacks.js`（列表/轨迹查看器/点击位置图/高频榜/项目管理）是自包含页面，可搬。
但登录壳/导航/角色体系来自 feedback 系统。剥离时二选一：
- **轻量壳**：一个登录页 + 侧边栏单页（仿 admin.js 的结构，几百行原生 JS），widget 页直接挂入；
- **无壳模式**：管理能力全部走 `/widget/admin/*` API + agent API，用 MCP/AI 或外部工具管理（开源场景很多人不要 UI）。

## 四、两种剥离形态与工作量

| 形态 | 内容 | 工作量 |
|---|---|---|
| A. 独立 FastAPI 项目 | 新仓库：backend（11 文件 + 4 注入点替换）+ sdk/ + docs/ + mcp/ + docker-compose 单容器（MySQL + 后端 + SDK 静态） | 1~2 天 |
| B. 开箱即用开源产品 | A + 独立 admin 壳 + 首次启动向导（建项目发 key）+ 英文 README + License + CI | 再加 1~2 天 |

## 五、离"合格开源"还差的清单（诚实版）

1. 测试里 hardcode 了 `admin/admin123` 与真实 MySQL——需改为可注入的测试配置
2. admin 壳是中文且绑定反馈系统角色体系——需国际化或砍掉
3. RAGFlow 集成是私有部署假设——开源版应把"咨询回答"抽象成可插拔 provider（RAGFlow/Dify/自定义 OpenAI 兼容端点）
4. 发分回调只做了 outbox+重试，缺调度式补偿（当前靠重启恢复）——开源版建议加后台定时扫表
5. SDK 尚无自动化前端测试（浏览器验收是手动的）——可补 Playwright 用例

## 六、建议时机（现在不动代码）

- 一期功能仍在快速迭代（语音二期/兑换/AI 分诊都要动 widget 模块）——**过早抽离会让每次迭代同步两份代码**
- 现在只需守纪律：新增代码继续留在 `widget_*` 边界内，不 import feedback 业务模块（当前已满足）
- 触发抽取的信号：①第三个外部项目要接入；②语音二期开发完毕功能趋稳；③决定开源推广
- 届时按本文档操作，半天搭出骨架，1~2 天全量迁移
