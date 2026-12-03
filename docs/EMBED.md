# HappyFeedback 接入指南 —— 5 分钟给你的网站装上反馈能力

> 前提：你已经用 `docker compose up -d` 把 HappyFeedback 跑起来（默认 `http://localhost:8700`）。
> 注意：**先建项目（第二节）再嵌入**——projectKey 不存在时 SDK config 拉取 404，悬浮球不出现。

## 一、嵌入代码（就是一行 script）

在你的网页 `<body>` 末尾加：

```html
<script src="http://localhost:8700/widget-sdk/feedback-widget.js"
        data-project-key="my-app" defer></script>
```

把 `localhost:8700` 换成你的服务域名，`my-app` 换成你在后台建的项目 key。
刷新页面，右下角出现 💬 悬浮球——接入完成。

## 二、先建项目

打开 `http://localhost:8700/admin/`（账号密码来自 `.env` 的 `ADMIN_USERNAME/ADMIN_PASSWORD`）→
「⚙️ 项目管理」→ 新建项目：

- **project_key**：`my-app`（和 script 里一致）
- **来源白名单**：你的站点 origin（如 `https://my-app.com`，每行一个；留空=不限）
- **积分/条**：提交奖励积分（0=不发）
- 收奖回调（可选）：你的系统按协议收 Webhook 给用户加权益

## 三、常用属性（都可选）

| 属性 | 作用 | 默认 |
|---|---|---|
| `data-default-role` | 默认反馈者身份 `user` / `pm` / `tester` | user |
| `data-user-endpoint` | 同域用户端点（如 `/api/v1/auth/me`），自动识别登录身份发积分 | 自动探测 JWT |
| `data-user-keys` | 追加探测的 localStorage token 键名 | 内置常见键 |
| `data-position` / `data-accent` | 悬浮球位置 br/bl/tr/tl / 主题色 | br / #4f7cff |
| `data-behavior` / `data-screenshot` | 会话行为流 / 提交自动截图，on/off/auto | auto（跟随服务端开关） |

### 内部平台示例（默认测试身份 + 指定用户键）

```html
<script src="https://feedback.mysite.com/widget-sdk/feedback-widget.js"
        data-project-key="my-app"
        data-default-role="tester"
        data-user-keys="my_platform_token"
        defer></script>
```

## 四、运行时 API（可选）

```js
FeedbackWidget.open();                      // 自己的按钮触发面板
FeedbackWidget.identify(userId);            // 登录后绑定用户（积分对账锚点）
FeedbackWidget.setRole('pm');               // 切换身份
FeedbackWidget.pickElement();               // 直接进入连续圈选模式（多选≤5）
FeedbackWidget.getPickedElements();         // 当前已圈选的元素数组
window.addEventListener('feedbackwidget:submitted', e => console.log(e.detail));
```

## 五、反馈者会看到什么

- **身份三选一**：👤 用户 / 🧭 产品 / 🧪 测试（进后台分角色治理）
- **🎯 圈选元素（连续多选，≤5 个）**：点「圈选元素」→ 页面进入选态（悬停高亮）→
  **逐个点击**出问题的元素，每锚定一个就挂虚线常驻框、顶部计数条 +1（重复点击同一元素会被拦）→
  Esc 或 ✓ 完成回到面板，每个已选元素一个可删除的 chip → 反馈自动锚定各自的 tag/文案/selector/位置
- 提交自动附带最近 20s 操作轨迹；测试环境可开行为流+截图（服务端 `.env` 开关）

## 六、React / Next.js / Vue 接入

SPA 一样是一行 script（放 `index.html` / `layout.tsx`）：

```tsx
// Next.js layout.tsx
<Script src="https://feedback.mysite.com/widget-sdk/feedback-widget.js"
        strategy="afterInteractive" data-project-key="my-app" />
```

登录后绑定身份：

```js
useEffect(() => { if (user?.id) window.FeedbackWidget?.identify(user.id); }, [user?.id]);
```

## 七、收奖 Webhook（可选）

配置项目的回调地址后，每次有效反馈会收到 HMAC 签名 POST（按 eventId 幂等入账），
协议与验签示例见 `tools/mock_reward_receiver.py`。

---

更多：AI 修复闭环（MCP）见 `mcp/`；部署与生产清单见 `DEPLOY-CHECKLIST.md`。
