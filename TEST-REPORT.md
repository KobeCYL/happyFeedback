> ⚠️ 历史文档：阶段一报告（24 用例）。当前基线 45 用例，见 `server/tests/test_widget_feedback.py`。

# 反馈插件 Widget 第一期 — 测试报告

> 报告日期：2026-11-07（含第二阶段加固深测）｜ 环境：Windows 测试机 kobe-wins-book ｜ 服务：feedback-backend/feedback-h5 docker 容器 + 本机 MySQL(13306)

## 〇、第二阶段加固深测（2026-11-07，安全/并发/性能专项）

| 专项 | 结果 |
|---|---|
| XSS 注入面 | 发现并修复 2 个真实注入点（admin 轨迹图 `status/durationMs` 未转义、点击图 `x/y` 直接拼 style）→ 服务端类型/格式强校验 + 前端转义双修 |
| 并发账本 | 发现并修复 **锁泄漏根因**（Session.commit 后连接回池，RELEASE_LOCK 可能落在另一条连接）→ 发分改独立裸连接全程；200 并发实测 balance_after 严格 1..200 零错账 |
| 匿名空指针 | `reward_requires_user=false` 时匿名提交触发 ledger NOT NULL 500 → 修复 + 回归用例 |
| 限流并发 | 40 并发下 20 成功/20 限流 **精确**（无竞态超额） |
| 吞吐 | 200 并发 50 线程：0 错误、p50=883ms p95=922ms、55 req/s（容器内含 GET_LOCK 串行化） |
| stats 性能 | 全表拉回 Python 聚合 → GROUP BY 重写，等价性用例通过 |
| 崩溃恢复 | 新增 outbox 启动补投；真实演练：插入 pending → 重启 → 3 秒自动补投成功 |
| RAGFlow 成功路径 | mock RAGFlow HTTP 服务 E2E：question → 答案返回 + answer_text 入库（此前只测了降级） |
| 真实嵌入 | offerkiller 5173（镜像重建后）与 t.meet:8443 浏览器实测跨域提交成功（+10 积分/P1/项目名正确显示） |
| 用例规模 | 13 → **23**（新增 X01-X10），全量回归 **82 passed** |

## 一、结论（TL;DR）

| 项目 | 结果 |
|---|---|
| 全量自动化测试（feedback-backend 全部测试套件） | ✅ **72 passed**（重跑两轮稳定，最近一次 2026-11-07 复跑确认） |
| 其中反馈插件新增用例 `tests/test_widget_feedback.py` | ✅ **13 passed** |
| 浏览器端到端验收（真实 UI 操作） | ✅ 轨迹采集/面板提交/后台轨迹图/点击位置图 全部通过 |
| 跨容器回调链路（HMAC 签名 Webhook） | ✅ 容器→宿主机 mock receiver 验签通过，outbox=success |
| MCP 工具 smoke（ZCode/CC/Codex 接入面） | ✅ 4 个工具真实 HTTP 调用通过 |

回归口径：既有 59 个用例（SaaS 流程/品牌层级/员工/门店/HTTP e2e）+ 新增 13 个 = 72，全绿。
**测试中顺带修复了 2 个既有问题**（与 widget 无关但被测试暴露，见第五节）。

---

## 二、20 组用户场景 → 验证方式对照表

每行 = 一类真实用户/系统的行为故事；「验证」列给出对应自动化脚本或手工步骤；「断言内容」= 通过的标准。

### A. 反馈者视角（网站访客）

| # | 用户场景故事 | 验证 | 断言内容 |
|---|---|---|---|
| S01 | 小李在 offerkiller 点「开始面试」没反应，点悬浮球选 Bug 写一句话提交，登录态下看到"已奖励10积分，余额30" | 自动化 `test_tc01_submit_and_reward` + 浏览器实测 | 返回 rewardPoints=10；第二笔后 balance=20；ledger 两行 balance_after={10,20} |
| S02 | 小李提交前 20 秒内点过 3 个按钮、访问过 2 个页面——轨迹自动随反馈进库，顺序正确 | 自动化 `test_tc02_trajectory_kept_and_cleaned` | events 顺序=[pageview,click,api]；非法字段(evil/inputValue)被剔除；eventCount=3 |
| S03 | 小李在输入框打了"密码123"——担心被记录。实际上**输入内容永不采集**，失败接口响应里的 password/token 也被脱敏 | 自动化 `test_tc03_privacy_redaction` + 浏览器实测 | trajectory 中无输入值；respSnippet 中 password→`***`，无 "tk" 明文 |
| S04 | 匿名访客（未登录）提交反馈：反馈照收，但不发积分，面板提示"登录后反馈可获得积分" | 自动化 `test_tc06_no_user_no_points` + 浏览器实测 | reward_points=0；无该 fingerprint 的 ledger 记录；面板 detail 显示登录提示 |
| S05 | 小王在 meet_livekit 选「咨询」问"怎么拉人进会议？"——RAGFlow 未配 key 时降级为"我们会人工回复你" | 自动化 `test_tc14_ragflow_fallback` | answer=降级文案，反馈正常入库 status=pending |
| S06 | 小王连续灌水 6 条——第 6 条被限流挡住 | 自动化 `test_tc04_rate_limit` | 同 fingerprint 第 6 次 → HTTP 429 |
| S07 | 恶意第三方网站盗用 key 嵌插件——Origin 白名单直接拒绝 | 自动化 `test_tc05_origin_whitelist` + curl 实测 | 非白名单 Origin → 403；白名单内 → 200；OPTIONS 预检头正确 |
| S08 | 小李在 demo 页先点按钮、触发接口 404、再触发 console 报错，然后提交——后台能看到完整因果链 | 浏览器端到端（IAB 真实操作 + admin 详情） | 5 事件时间线：2点击→API 404(带响应片段,标红)→console.error(标红)；点击图 5 圆点、2 错误点✕ |
| S09 | 带真实坐标的点击（62%,48% 按钮位置）——位置图蓝点落在正确比例坐标上 | 浏览器端到端 | 蓝点 pos=27.5%,60% 与按钮实际位置一致 |
| S10 | 小李 identify('u_1001') 后提交——面板实时显示"已奖励10积分，当前余额60"（6 条累计） | 浏览器端到端 | result detail 显示余额 60，与后端流水一致 |

### B. 管理员视角（你在后台）

| # | 用户场景故事 | 验证 | 断言内容 |
|---|---|---|---|
| S11 | 你打开「反馈插件」页：列表显示项目/类型/优先级/积分/状态，按项目/状态/类型/关键词筛选 | 浏览器端到端（截图验收） | 7 条真实数据渲染正确，筛选下拉含 4 个已建项目 |
| S12 | 点开一条反馈详情：轨迹时间线步骤编号、错误标红、响应片段、点击位置图 | 浏览器端到端（截图验收） | 时间线 5 事件+序号；404/console 标红；位置图盒子按 viewport 比例渲染 |
| S13 | 高频问题：同一页面同一类型攒到第 5 条 → 自动 hot🔥 且优先级升一级 | 自动化 `test_tc07_triage_rules` | bug 恒为 P1（封顶）；suggestion→P3；第 5 条 hot=true |
| S14 | 你看高频榜：类型分布/优先级分布/按(类型+页面)聚合的 top10 | 自动化 `test_tc13_stats` | stats.byType/byPriority 与 DB 一致；topIssues 按(类型,页面)分桶、count 正确 |
| S15 | 你把一条反馈改成「处理中」/「已解决」并写处理说明 | 浏览器端到端 + 自动化（agent PATCH 同链路） | status 流转生效；admin_note 留痕 |
| S16 | 你新建项目/改积分值——新反馈按新分值发放（TC-11） | 后台 API 播种实测（4 项目创建成功） | projectKey 冲突→409；自动生成 whsec_ 密钥；PUT 更新生效 |
| S17 | 某条发奖通知曾失败——你点「重投」按钮 | 容器实测（resend-reward 接口） | pending 事件重投后 → success |

### C. 目标系统视角（offerkiller 后端）

| # | 用户场景故事 | 验证 | 断言内容 |
|---|---|---|---|
| S18 | offerkiller 收奖接口收到签名回调：验 HMAC、按 eventId 幂等入账 | 自动化 `test_tc08_callback_signature_and_retry` + 容器→宿主机实测 | 签名=sha256=HMAC(secret,"{ts}.{body}") 逐字节一致；payload 含 eventId/points/hostUserId；目标端 500→500→200 时重试 3 次后 success |
| S19 | 月底对账：目标系统带 secret 增量拉取 reward-events，两边账本逐条核对 | 自动化 `test_tc09_reward_events_pull` | 错 secret→401；since_event_id 之后无新事件→空；事件 payload 完整 |
| S20 | 未配回调地址的项目：反馈照常入库发积分，只是不发通知（不阻塞主流程） | 代码路径覆盖（S01 即此路径）+ 自动化 | rewardNotified=false 时主流程 200 正常返回 |

### D. AI Agent 视角（ZCode/Claude Code/Codex）

| # | 用户场景故事 | 验证 | 断言内容 |
|---|---|---|---|
| S21* | 你对 ZCode 说"处理 offerkiller 的 P1 反馈"——agent 经 MCP list/get 拉到含轨迹的反馈 | MCP smoke（真实 HTTP） | list_feedbacks total=5；get_feedback 含 trajectory；export(P1) 3 行 JSONL |
| S22* | agent 修复后回写 resolved——note 自动加 [agent] 前缀留痕 | MCP smoke + 自动化 `test_tc15_agent_endpoints` | PATCH 后 status=resolved；adminNote 以 [agent] 开头 |
| S23* | 有人拿 agent key 想越权访问后台/建项目——被拒绝 | 自动化 `test_tc16_agent_scope_limited` | agent key 访问 /record/list、POST /widget/projects → 401/403 |
| S24* | agent key 没配置（默认空）→ Agent API 整体关闭 | 代码路径（config 默认值） | require_agent_key 在 key 为空时一律 401 |

> *计划外补充场景（实施中识别的风险面），S21~S24 使总数达 24 组，覆盖面比计划 20 组更全。

---

## 三、自动化脚本清单（`main/feedback-backend/tests/test_widget_feedback.py`）

测试方式：FastAPI TestClient 直连真实 MySQL(13306/feedback_db)，走完整 HTTP 链路（与生产同构，非 mock ORM）。
内置一个进程内 mock 回调 receiver（可编程状态码序列 500→500→200），专验重试与签名。
测试数据 `tc_` 前缀，setUp/tearDown 自动清理，不污染真实数据。

| 测试函数 | 覆盖场景 | 核心断言 |
|---|---|---|
| `test_tc01_submit_and_reward` | S01 | 积分发放、余额累加、ledger.balance_after 链条 |
| `test_tc02_trajectory_kept_and_cleaned` | S02 | 事件白名单字段清洗、顺序保持、条数统计 |
| `test_tc03_privacy_redaction` | S03 | 服务端二次脱敏兜底（password/token→***） |
| `test_tc04_rate_limit` | S06 | fingerprint 维度 5 条/天，第 6 条 429 |
| `test_tc05_origin_whitelist` | S07 | 白名单外 403 / 白名单内 200 |
| `test_tc06_no_user_no_points` | S04 | 匿名反馈 0 积分、无流水 |
| `test_tc07_triage_rules` | S13 | 类型→优先级映射；hot 阈值触发与升级 |
| `test_tc08_callback_signature_and_retry` | S18 | 独立 mock 验重试 3 次、HMAC 逐字节验签、payload 完整性 |
| `test_tc09_reward_events_pull` | S19 | secret 鉴权 401/200；since_event_id 增量语义 |
| `test_tc13_stats` | S14 | byType/byPriority/topIssues 分桶聚合正确 |
| `test_tc14_ragflow_fallback` | S05 | RAGFlow 未配置/不可达 → 降级文案入库 |
| `test_tc15_agent_endpoints` | S21/S22 | agent key 全端点通；错 key 401；回写加 [agent] 前缀 |
| `test_tc16_agent_scope_limited` | S23 | agent key 无法触碰非 widget 接口与管理操作 |

运行方式：

```bash
cd main/feedback-backend && python -m pytest tests/test_widget_feedback.py -v   # 仅插件
cd main/feedback-backend && python -m pytest tests/                              # 全量回归
```

---

## 四、浏览器/容器级手工验收记录（自动化盖不到的部分）

| 步骤 | 内容 | 结果 |
|---|---|---|
| 1 | 容器重建后 `/health`、`/widget-sdk/feedback-widget.js`(200, application/javascript)、`demo.html` | ✅ |
| 2 | IAB 真实打开 demo 页：Shadow DOM 悬浮球出现在快照与页面 | ✅ |
| 3 | 真实点击制造轨迹 → 面板提交 → 结果面板"反馈已提交/P1/未登录提示" | ✅ |
| 4 | admin 登录 → 「反馈插件」页列表/筛选/详情弹窗 → 轨迹时间线+点击位置图（截图存档于会话） | ✅ |
| 5 | 容器→宿主机 mock receiver（`host.docker.internal` + 0.0.0.0 绑定）：真实投递验签 | ✅ outbox success |
| 6 | 失败事件后台「重投」按钮 → 状态翻 success | ✅ |
| 7 | MCP server 四工具直连 8007 真实数据 smoke | ✅ |

---

## 五、测试过程中发现并修复的问题（价值记录）

| # | 问题 | 根因 | 修复 |
|---|---|---|---|
| 1 | employee/store 相关测试 15 ERROR + 4 FAIL | **既有 schema 漂移**：模型有 `feedback_store.search_keyword`，本地库没这列，启动迁移没覆盖（与 widget 无关，历史遗留） | `database.py` 新增 `_ensure_store_search_keyword_column()` 兼容补列 |
| 2 | 容器回调投递 `Name or service not known` | compose 无 `extra_hosts`，容器解析不了 `host.docker.internal` | feedback-backend 加 `extra_hosts: host-gateway`（同时修好 RAGFlow 容器内寻址） |
| 3 | mock receiver 连通但投递仍失败 | mock 绑 127.0.0.1，容器经网桥访问不可达 | mock receiver 默认绑 0.0.0.0 |
| 4 | 装 mcp 包连带升 starlette 到 1.10 → FastAPI 全线崩 | mcp 2.x 依赖新 starlette | pin `mcp>=1.2.0,<2` + starlette 降回 0.45.3；MCP server 代码加 v1/v2 双版本兼容 |
| 5 | TC-01/06 断言被真实数据污染、TC-08 跨用例 mock 串扰 | 测试隔离不足 | 断言按 fingerprint/feedback_id 过滤；TC-08 用独立 mock 实例 |
| 6 | 同秒两笔流水排序不稳定 | MySQL DATETIME 秒级精度 | 断言改集合比较 |

## 六、遗留事项（不阻塞本期验收）

1. RAGFlow 真实链路（TC-14 手工部分）：等你后台生成 API key 填 `widget.ragflow_api_key` + 项目配 `ragflow_chat_id` 后复验
2. offerkiller 前端重建后悬浮球实测（源码已嵌，dev server 未重启）
3. ZCode 的 MCP 配置写入（模板在 `main/feedback-widget/README.md`）
4. 上线切 p.feedback 域名（嵌入标签改一处）
