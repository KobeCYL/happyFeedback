> ⚠️ 历史文档：写于独立仓库抽取前（路径/端口为旧 monorepo 语境）。当前部署：仓库根 `docker compose up -d`（:8700），迁移见 AGENTS.md。

# 反馈插件 · 生产部署 Checklist（Windows 测试 → Mac 生产）

> t = Windows 测试机（已全部验证通过）；p = Mac 生产（100.76.137.101，同 compose 全模块）。
> 生产部署遵循仓库 AGENTS.md 的 t/p 拓扑：`p.feedback` → Mac:8007。

## 一、Mac 生产部署步骤（按序执行，每步可验证）

### 1. 同步代码到 Mac

```bash
# Mac 上拉取本仓库最新代码（含 main/feedback-widget/ 全部新文件）
cd ~/code/xiaozhi-esp32-server && git pull   # 分支：crm-feedback-test-env（或经 .trae/skills/tailscale-prod-sync 流程）
```

- [ ] 确认 `main/feedback-widget/`（SDK+demo+README+examples+mcp+skills）已在 Mac
- [ ] 确认 `main/feedback-backend/app/application/widget_*.py`、`app/interfaces/api/widget_*_controller.py`、`tests/test_widget_feedback.py` 已在
- [ ] 确认 `main/feedback-backend/app/main.py`（outbox 恢复）、`app/shared/config.py`（FEEDBACK_WIDGET_* env）、`app/infrastructure/persistence/database.py`（search_keyword 补列）已更新

### 2. config.yaml 关键项（Mac 上改生产值）

- [ ] `widget.agent_key`: 生产独立随机 key（不要复用测试环境 `wak_YOUR_AGENT_KEY...`）
- [ ] `widget.ragflow_base_url`: Mac 容器内可达的 RAGFlow 地址（Mac 上跑 RAGFlow 则 `host.docker.internal:80`，否则按实际）
- [ ] `widget.ragflow_api_key`: RAGFlow 后台生成的生产 key
- [ ] `ip_rate_limit_per_day: 20` 保持（若某项目预期反馈量大，按项目用 fingerprint 5/天 + 全局调）

### 3. 容器重建（Mac）

```bash
cd main/xiaozhi-server
docker compose -f docker-compose_all.yml up -d --build feedback-backend feedback-h5
```

- [ ] compose 已含 feedback-backend `extra_hosts: host-gateway`（发奖回调/RAGFlow 需要解析 host.docker.internal）
- [ ] compose 已含 feedback-h5 `WIDGET_UI_DIR=/feedback-widget/widget` + 卷 `../feedback-widget:/feedback-widget`
- [ ] `curl -s http://localhost:8007/health` → ok
- [ ] `curl -sI http://localhost:8007/widget-sdk/feedback-widget.js` → 200 application/javascript
- [ ] Mac 首次启动自动建 4 张 widget_* 表（create_all），无需手工迁移

### 4. 项目播种（Mac 的 feedback_db 是独立库，需重播项目）

admin（p.feedback-admin）→「反馈插件」→ 项目管理 → 为每个项目建行：
- [ ] `offerkiller` / `meet-livekit` / `resumefilter`（origins 填**生产域名**：`https://offerkiller.new123.vip:8443` 等）
- [ ] 每项目记录自动生成的 `whsec_*`（发奖回调验签用，目标系统侧要一致）
- [ ] 有发奖能力的项目配 `reward_callback_url`（生产目标系统地址）

### 5. 嵌入标签切生产域名

三个项目源码里已嵌 `t.feedback.new123.vip:8443`，生产构建前改为：
```
https://p.feedback.new123.vip:8443/widget-sdk/feedback-widget.js
```
- [ ] offerkiller：`frontend/index.html` + `frontend/public/landing.html`（+根目录 landing.html 副本）
- [ ] meet_livekit：`web/index.html`、`app.html`、`replay.html`（Caddy 热挂载，改完即生效）
- [ ] resumeAIFilter：`frontend/app/layout.tsx`（next/script）
- [ ] 各项目重建/重启后浏览器确认悬浮球 + 跨域提交

### 6. 目标系统发奖接收端（按 README 协议实现）

- [ ] 实现 `POST /api/rewards/callback`：HMAC 验签（示例代码在 feedback-widget/README.md）+ 按 eventId 幂等入账
- [ ] 配置项目的 reward_callback_url 指向它，用 mock receiver 或真实反馈验一次签名通过
- [ ] （可选）实现对账定时任务：带 secret 调 `/api/v1/widget/public/reward-events?since_event_id=` 每日核对

### 7. AI Agent 接入（可选，部署后随时可加）

- [ ] 在使用 AI 的机器上装依赖：`pip install "mcp>=1.2.0,<2" httpx`
- [ ] MCP 配置（ZCode/Claude Code/Codex 通用 stdio 格式，snippet 在 `mcp/zcode-mcp-snippet.json`）
- [ ] 对 AI 说"处理 offerkiller 的 P1 反馈"验证闭环（skill 剧本：`skills/feedback-triage/`）

## 二、已知差异与注意

| 项 | 测试环境 | 生产 |
|---|---|---|
| 域名 | t.feedback / t.offerkiller / t.meet | p.feedback / offerkiller.new123.vip / t.meet（meet 生产未定，先按测试域名嵌） |
| widget DB | Windows 13306 独立 | Mac 13306 独立（数据不互通，需重播项目） |
| agent_key | wak_YOUR_AGENT_KEY | 换新随机值 |
| RAGFlow | Windows 容器 80 | 按 Mac 实际部署 |
| meet 悬浮球 | t.meet:8443 已实测通过 | meet 生产域名定了之后补 origins 白名单 |

## 三、回滚

- 后端代码问题：Mac 上 `git checkout <上一提交> && docker compose -f docker-compose_all.yml up -d --build feedback-backend`
- widget 表独立、不碰 feedback_record 等既有业务，回滚无数据迁移负担（4 张 widget 表留着无害）
- SDK 无侵入：从 HTML 移除一行 `<script>` 即完全下线
