# HappyFeedback 闭环升级 · 富计划（2026-12-03 批准，6 阶段）

> 状态：执行中。本文件是执行依据（防发散）；范围只由 §3 定义，表外需求停下确认。
> 部署边界：本轮只部署 Windows 测试（t.widget / localhost:8700），Mac 生产不动。

## Context

三天试用暴露 5 组问题：① 证据只有"20 秒事件列表 + 1 张截图"；② 详情弹框被 `.modal-card{max-width:500px}`（admin.css:229）夹窄；③ 状态没有"谁修的、谁验收的"，AI 修完可直接标已解决——闭环断在验收；④ 新项目接入要人手抄 key，AI 无建项目能力；⑤ 无看板，全员共用 admin/admin123。

目标闭环：**反馈 → 修复报告(现状/根因/期望×5/方案) → AI 验收 → 开发验收 → 测试验收 → 验收完**，测试环境加"测试级"重度采集。

## 用户场景故事（S1–S9）

| # | 现在 | 之后 |
|---|---|---|
| S1 | 测试提交：身份+圈选+20s 轨迹+截图 | 测试级项目同时录会话、网络请求/响应体、console、浏览器存储；提交后回放异步补传 |
| S2 | 500px 窄条滚到底 | 1320px 双栏：左证据 Tab，右工作流 |
| S3 | PM 点"处理中/已解决"，无修复人 | 待修复→修复中→修复完→验收完（旁路：不修复/垃圾） |
| S4 | AI 修完直接标已解决 | AI 必须交修复报告：现状故事/根因/期望故事×5/方案/AI 验收，才进"修复完" |
| S5 | 没有验收人 | 开发点"开发验收"、测试点"测试验收"；三关全过自动"验收完"，任一关不过自动回"修复中" |
| S6 | 按项目+角色筛只能靠后台点 | API / MCP / 后台都支持 project_id + reporter_role（+验收状态）过滤 |
| S7 | 人工建项目、抄 key、手写 script | AI：create_project → get_embed_guide → 按框架写一行 → 自检 |
| S8 | 全员 admin/admin123 | 账号=用户名/密码/角色/关联项目，权限矩阵生效 |
| S9 | "测试报了几个 bug"只能手筛 | 看板：角色×类型矩阵/状态漏斗/验收进度/Top 反馈者/趋势，点数字弹明细 |

## §3 范围

**做**：P0 地基 · P1 闭环(S2–S6) · P2 重度采集(S1) · P3 协作(S8–S9) · P4 AI 接入(S7) · P5 后端诊断。
**不做（backlog）**：Mac 生产部署（待用户确认）；用户级会话录制；跨页面刷新连续录制与 IndexedDB 全量导出；录像导出 mp4；按项目独立 agent key；项目删除；IM/邮件通知。

## §4 关键假设

| # | 假设 | 验证 | 回退 |
|---|---|---|---|
| A1 | MySQL8/SQLite 都能通用补列（SQLite JSON→TEXT） | P0 对本地 SQLite 跑全量 pytest | 按引擎分别写 SQL |
| A2 | rrweb 2.3.1(MIT) UMD 可 vendor，仅测试级懒加载 | 下载核对版本头 | 每 2s 截图序列低帧回放 |
| A3 | 浏览器支持 CompressionStream('gzip') | E2E 看上传体积 | 明文 JSON+更低上限 |
| A4 | 录制 gzip 后 <500KB 过 nginx 默认 1MB | E3 看成功率 | 分片上传或调 location 体积 |
| A5 | 反馈先落库、录制异步补传不拖慢提交 | E2E 计时 | — |
| A6 | 宿主页面与 API 同源，X-FB-Trace 不触发预检 | 网络面板 | 加来源白名单 |
| A7 | 宿主后端日志须宿主装钩子上报 | 示例 FastAPI 跑通 | 只保留浏览器侧数据 |
| A8 | 四宿主后端都是 FastAPI（未逐一核实） | P5 开工前确认 | 补对应钩子或跳过 |
| A9 | 测试基线 30 passed（文件型 SQLite） | 每阶段全量跑 | — |

## §5 角色与权限 + 词表

| 能力 | 管理员 | 产品 | 开发 | 测试 | AI(agent key) |
|---|---|---|---|---|---|
| 看反馈/详情（范围内项目） | ✓ | ✓ | ✓ | ✓ | ✓ |
| 改优先级/备注 | ✓ | ✓ | – | – | 优先级 |
| 领走/打回/不修复/垃圾 | ✓ | ✓ | ✓ | 打回 | ✓（不含验收完） |
| 修复报告 + AI 验收 | ✓ | – | ✓ | – | 仅 AI 关 |
| 开发验收 / 测试验收 | ✓ | – | 开发关 | 测试关 | 禁止(403) |
| 项目管理 / 用户管理 | ✓ | – | – | – | 建项目（需开关） |
| 看板 | ✓ | ✓ | ✓ | ✓ | ✓ |

env 的 admin 保留为引导管理员；旧 token super_admin 按 admin 处理；非管理员只看"关联项目"（空=全部）。
词表：状态 `pending_fix/fixing/fixed/accepted/wontfix/spam`；验收 `pending/passed/failed`；账号角色 `admin/pm/dev/tester`；采集级别 `user/test`。
旧状态映射：pending→pending_fix，triaged→fixing，resolved→fixed，wontfix/spam 不动。

## 流程图

```mermaid
flowchart LR
  A[待修复 pending_fix] -->|领走 AI/开发| B[修复中 fixing]
  B -->|报告+AI验收通过| C[修复完 fixed]
  C -->|开发✓ 且 测试✓| D[验收完 accepted]
  C -->|任一关✗ 自动| B
  B -->|打回| A
  A & B & C -.->|旁路 不修复/垃圾| E[wontfix/spam]
  D -.->|回归失败重开| B
```

```mermaid
flowchart LR
  AI[AI 编码器] -->|list_feedbacks project_id+role+status| MCP[MCP Server]
  MCP --> F[get_feedback 轨迹+selector+诊断]
  F --> CODE[改宿主代码并自测]
  CODE --> R[submit_fix_report 现状/根因/期望x5/方案/AI验收]
  R --> C1[状态=修复完]
  C1 --> DEV[开发验收 后台] --> QA[测试验收 后台] --> ACC[自动=验收完]
```

```mermaid
flowchart TB
  subgraph 宿主页面（测试级）
    SDK[feedback-widget.js 轻] --> FB[POST /public/feedback 先落库]
    SDK -->|懒加载| REC[feedback-recorder.js + rrweb]
    REC --> BUF[环形缓冲 ≤120s/6MB 分段]
    SDK -->|同源请求带 X-FB-Trace| API2[宿主 API]
  end
  FB --> ATT[POST /public/attachment/recording  gzip ⚠体积]
  BUF --> ATT
  SDK --> DIA[POST /public/attachment/diagnostics 网络体/console/存储]
  API2 -->|钩子读 trace| HD[POST /public/host-diagnostics X-Widget-Project-Secret]
  ATT --> DISK[data/recordings + widget_feedback_diagnostics]
  DIA --> DISK
  HD --> HDB[widget_host_diagnostic]
  DISK & HDB --> ADMIN[后台详情 Tab：回放/网络/存储/后端]
```

## UI 初绘

```
详情(≥1100px 双栏，窄屏单列)                                   看板
┌ 反馈详情 [待修复] P1 #id ────────────────── ✕ ┐   ┌ 看板 项目[▾] 近[30天▾] ────────────┐
│ 证据 60%            │ 工作流 40%             │   │ [总数][待修复][修复中][修复完][验收完]│
│ [🎬回放][📸截图]     │ 项目/角色/类型/用户/页面│   │           Bug  建议  体验  咨询     │
│ [🖱轨迹][🌐网络]     │ 原话                   │   │ 👤用户     [ 8] [ 4]  [ 1]  [ 0]    │
│ [💾存储][🖥后端]     │ 🎯 圈选元素卡片         │   │ 🧭产品     [ 2] [ 3]  [ 0]  [ 0]    │
│ ▶ ────●───── 0:37  │ 📋 报告 现状/根因/期望n/5│   │ 🧪测试     [ 5] [ 0]  [ 2]  [ 1]    │
│                    │ ✅AI  ✅开发  ⏳测试      │   │ 状态漏斗▓▓▓░  验收 AI6/8 开发5/8 测试4/8│
│                    │ 处理:状态(按角色)优先级备注│   │ Top反馈者 #42×9 …   趋势 ▁▃▂▅▇▆    │
└────────────────────┴────────────────────────┘   └──────────────────────────────────┘
  Esc/点遮罩可关；无数据的 Tab 不显示               点任意数字 → 弹窗明细(复用反馈表格→可进详情)
```

## §9 方案要点（复用点）

- 迁移：`database.py` `_ensure_legacy_columns` → `_ensure_schema()`（双引擎通用补列，SQLite TEXT/MySQL JSON）+ `_migrate_status_values()`；不吞异常改记日志
- 状态：唯一写入点 `update_feedback`（service:749）；建单默认 service:539
- 项目创建：从 `widget_admin_controller.py:84-115` 搬 service `create_project()`（复用 `_slugify`、`whsec_` 生成）
- 看板：复用 `get_stats` `_group_count` 模式；UI 复用 `.stat-grid/.sat-bars/.trend-bars`
- 上传先例：`X-Widget-Project-Secret`（public:228-230）
- `?v=` 不同步根治：index.html import map（`#api`/`#ui`…）单点版本
- MCP：FastMCP `@mcp.tool()` 模式；默认端口 8007→8700

## §10 数据库

| 表 | 变更 | 字段 |
|---|---|---|
| widget_project | 改 | +capture_level VARCHAR(16) 默认 user |
| widget_feedback | 改 | status 枚举替换（默认 pending_fix）；+fix_report JSON；+ai/dev/qa_acceptance VARCHAR(16) 默认 pending（各建索引）；+recording_path/bytes/duration_ms/event_count；+capture_level；+fixed_at/accepted_at |
| widget_user | 新 | id、username(唯一)、password_hash、display_name、role、project_ids JSON、enabled、last_login_at、create_date |
| widget_feedback_diagnostics | 新 | id、project_id(FK)、feedback_id(唯一)、trace_id、payload JSON、create_date |
| widget_host_diagnostic | 新 | id、project_id(FK)、trace_id、kind(log/cache)、level、source、message、data JSON、ts；索引(project_id,trace_id,ts) |

## §11 阶段与验收

| 阶段 | 里程碑 | 验收标准 |
|---|---|---|
| P0 地基 | 通用补列+状态迁移；新枚举；capture_level 下发；import map+ui.js | 部署前 mysqldump；TC-43/44/55 绿；重启后新列在、旧值已映射 |
| P1 闭环 | 新详情页；fix service；agent 路由；MCP 工具；剧本 | TC-45~48 绿；1440 宽详情卡 ≥1300px；MCP 真提报告后台见三关 |
| P2 重度采集 | vendor rrweb；recorder；attachment；回放/网络/存储面板 | TC-56/57 绿；E3 可回放；用户级项目无录制请求 |
| P3 协作 | 账号表与登录；权限矩阵；看板 | TC-49~52 绿；tester 只见关联项目；看板点格弹明细 |
| P4 AI 接入 | create_project 服务化；agent 项目工具；embed-guide；文档校正 | TC-53/54 绿；开关关 403、开后建项目→guide→config 200 |
| P5 后端诊断 | trace 头；host-diagnostics；FastAPI 钩子；后端 Tab | TC-58 绿；示例后端日志出现在面板 |

### 验收测试用例

| TC | 阶段 | 步骤 | 期望 | 方式 |
|---|---|---|---|---|
| 43 | P0 | 插旧状态行后跑两次迁移 | 首次映射新枚举、二次无变化、wontfix/spam 不动 | 自动 |
| 44 | P0 | 删一列后启动 | 列恢复、数据不丢 | 自动 |
| 45 | P1 | PATCH 各状态与非法值 | 合法落库；非法 422 | 自动 |
| 46 | P1 | agent 提交报告（期望 5/0/6 条、超长） | 5 条→fixed 且 ai=passed；0/6 条 422；超长截断 | 自动 |
| 47 | P1 | dev✓→qa✓；qa✗；agent 设人工关 | 全过=accepted；qa✗=fixing；agent 403 | 自动 |
| 48 | P1 | agent list 带 project_id+reporter_role | 仅匹配项且含 projectKey | 自动 |
| 49 | P3 | 建三角色账号、重名、停用后登录 | 409；role 正确；停用 401 | 自动 |
| 50 | P3 | dev 建项目/测试验收；tester 开发验收；读范围外项目 | 均 403；env admin 通过 | 自动 |
| 51 | P3 | 3 角色×2 类型后取 dashboard | byRoleType 正确；daily 合计=total；topReporters 降序 | 自动 |
| 52 | P3 | 旧 super_admin token | 按 admin 放行 | 自动 |
| 53 | P4 | 开关关/开 agent 建项目 | 关 403（tc16 仍过）；开返回 id/key/snippet；重名 409 | 自动 |
| 54 | P4 | get_embed_guide | 各框架片段含正确 key/sdkUrl | 自动 |
| 55 | P0 | 项目 test 级 / env 上限 user | captureLevel 正确降级 | 自动 |
| 56 | P2 | 上传 gzip 录制；非 gzip/超大/结构非法/会话不符 | 落盘回填；413/422/403 | 自动 |
| 57 | P2 | diagnostics 超长网络体、password 键、非法结构 | 截断、掩码、丢弃 | 自动 |
| 58 | P5 | 正确/错误 secret；超 2000 条；时间窗读 | 入库/401；截断；窗口正确 | 自动 |
| E1 | P1 | 1440 宽开详情 | ≥1300px 双栏、Esc/遮罩可关 | 手工 |
| E2 | P1 | MCP 真调 submit_fix_report | 报告与三关展示正确 | 手工 |
| E3 | P2 | 演示页操作 20s 后提交 | 可回放；用户级项目无录制请求 | 手工 |
| E4 | P3 | tester 登录；看板点单元格 | 仅关联项目；弹明细 | 手工 |
| E5 | P4 | MCP 建项目按 guide 嵌入空白页 | config 200、悬浮球出现 | 手工 |
| E6 | P5 | 示例后端装钩子后提交 | "后端"Tab 显示对应日志 | 手工 |

### 待拍板（默认已按推荐执行，不同意随时改）

1. 用户管理对象=后台成员账号（用户未选，若要反馈面板登录账号，P3 前说一声）
2. 旧"已解决"→修复完（待补验收）
3. 三关全过自动"验收完"；管理员可手工改
4. 期望故事：服务端收 1–5 条，剧本要求写满 5 条，后台显示 n/5
5. agent 建项目默认关，测试环境开（WIDGET_AGENT_PROJECT_WRITE）
6. 五个测试项目采集级别直接切"测试级"
7. 录制隐私：密码框/密码类存储键掩码、页面显示"测试录制中"；仅测试级
8. 后端钩子装四个测试系统后端，只改工作区文件不代提交
9. nginx 体积上限先不动，E3 不过再调
10. 每阶段末部署 t.widget 并汇报
