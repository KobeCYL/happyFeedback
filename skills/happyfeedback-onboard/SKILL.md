---
name: happyfeedback-onboard
description: 给任意网站/AI 项目一键接入 HappyFeedback 反馈插件——建项目拿 key、按框架生成嵌入代码、自检验证。当用户说"给这个项目接入反馈/加个用户反馈入口/接 happyFeedback"时使用。
---

# 一键接入 HappyFeedback（AI 全自动）

前置：已配置 `feedback-widget` MCP（工具：list_projects / create_project / get_embed_guide / get_stats…）。
服务端若未开 `widget.agent_project_write`，create_project 会 403——此时请管理员在后台手动建项目，其余步骤不变。

## 工作流

1. **查重**：`list_projects()` —— 目标项目可能已接入（同 projectKey 直接复用，跳到第 3 步）。
2. **建项目**：`create_project(name="目标系统名", project_key="their-system", capture_level="user")`
   - capture_level：内部测试系统可传 "test"（开启会话录制/网络诊断）；面向真实用户一律 "user"。
   - 有域名就传 allowed_origins（来源白名单）；没有先留空（不限）。
3. **生成接入代码**：`get_embed_guide(project_key="their-system", framework="next"|"vite"|"html"|"python")`
   —— 按对方项目框架选；返回可直接粘贴的一行 script + 自检 curl。
4. **写入对方项目**：按 guide 修改对应入口文件（Next=app/layout.tsx，Vite/Vue=index.html，传统站=</body> 前）。
5. **自检**：
   - `curl` guide 里给的 config URL → 返回 200 且 `projectKey` 正确；
   - 打开对方站点页面 → 右下角出现 💬 悬浮球。
6. **端到端验证**：面板提一条测试反馈 → `list_feedbacks(project_key="their-system")` 能看到 → 完成。

## 规则

- project_key 用小写字母/数字/`-`/`_`，语义化命名（如 `order-system`）。
- 真实用户项目不要开 test 采集级别（含录制与网络诊断，仅限内部测试）。
- 不要把验签密钥/agent key 写进对方仓库或输出。
- 接入后如果对方想要积分闭环，提醒管理员在后台配置收奖回调（见 README「奖励回调协议」）。
