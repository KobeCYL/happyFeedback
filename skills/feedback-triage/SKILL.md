---
name: feedback-triage
description: 批量处理用户反馈（bug/建议/咨询）——通过 feedback-widget MCP 读取反馈记录与操作轨迹，定位目标项目代码并修复，回写处理状态。当用户说"处理反馈/修复用户报的bug/清理P1反馈"时使用。
---

# 用户反馈批量分诊与修复

## 前置

- 已配置 `feedback-widget` MCP server（工具：list_feedbacks / get_feedback / get_stats / update_feedback / export_feedbacks）
- 知道要处理哪个项目（project_key，如 `offerkiller` / `meet-livekit` / `resumefilter`），以及该项目源码位置

## 工作流

1. **先看统计定盘子**：`get_stats(project_key=...)` → 看 topIssues 高频榜（count 高、hot=true 的优先）和 byType 分布。
2. **拉待处理清单**：`list_feedbacks(project_key=..., status='pending')`，按优先级排序（P1 → P2 → P3 → P4；hot 置顶）。一次批量建议 ≤10 条。
3. **逐条读轨迹**：`get_feedback(feedback_id)` 必读 `trajectory.events`——它给出因果链：
   - `click.target`/`selector` → 用户点了哪个按钮
   - `api.status` + `respSnippet` → 哪个接口挂了、后端报了什么错
   - `js_error.message`/`source` + `console_error.stack` → 前端异常与出处文件
   - 结合 `pageUrl` 与目标项目源码定位代码位置。
4. **修复**：在目标项目源码中定位并修复；改完跑该项目的测试/构建验证。修复必须可验证——跑不了测试的（纯 UI 主观问题等）不要标 resolved。
5. **回写**：`update_feedback(feedback_id, status='resolved', admin_note='修复说明:改了什么文件什么逻辑')`；
   - 定位不了 / 需求要产品拍板 → `status='triaged'`，note 写清卡在哪
   - 垃圾/重复灌水 → `status='spam'`
   - 咨询类已由 RAGFlow 回答 → 无需处理；答得不好可 `status='resolved'` 并补充正确答案到 note
6. **汇报**：输出处理摘要表：反馈ID / 类型 / 优先级 / 结论（已修复|已分诊|无法定位）/ 关键改动。

## 规则

- **只处理分配给你的项目**，不要跨项目改代码。
- 轨迹是用户侧视角，可能与代码事实不符——以代码为准，轨迹用来缩小范围。
- 一条反馈一个结论，不允许跳过不写状态；确实复现不了的写 `triaged` + 复现尝试说明。
- admin_note 写人话：改了什么文件、什么逻辑、怎么验证的。
- P1 的 bug 优先级最高；hot 问题即使低优先级类型也建议当批次一起处理。
