---
name: feedback-triage
description: 批量处理用户反馈（bug/建议/咨询）——通过 feedback-widget MCP 读取反馈记录与操作轨迹，定位目标项目代码并修复，提交结构化修复报告（现状/根因/期望×5/方案），等人工开发+测试双验收后自动闭环。当用户说"处理反馈/修复用户报的bug/清理P1反馈"时使用。
---

# 用户反馈批量分诊与修复（闭环版）

## 前置

- 已配置 `feedback-widget` MCP server（工具：list_feedbacks / get_feedback / get_stats / submit_fix_report / update_feedback / export_feedbacks）
- 知道要处理哪个项目（project_key 或 project_id，列表行里都有），以及该项目源码位置

## 状态机（先读懂再动手）

```
pending_fix(待修复) → fixing(修复中) → fixed(修复完) → accepted(验收完)
三关验收：ai(你提交报告自动置) → dev(开发) → qa(测试)；dev+qa 全过自动 accepted
旁路：wontfix/spam。你（AI）最多把状态推到 fixed；accepted 只能由人工产生。
```

## 工作流

1. **先看统计定盘子**：`get_stats(project_key=...)` → topIssues 高频榜（count 高、hot=true 优先）+ byType 分布。
2. **拉待处理清单**：`list_feedbacks(project_key=..., status='pending_fix')`，按 P1→P4 排序、hot 置顶；一次 ≤10 条。
   也可按角色拉：`reporter_role='tester'`（测试报的通常是可复现 bug）/ `reporter_role='pm'`（需求类）。
3. **领走**：`update_feedback(id, status='fixing', admin_note='领走：开始定位')`——防止与别人重复修。
4. **逐条读证据**：`get_feedback(feedback_id)` 必读：
   - `trajectory.events`：click.target/selector → 用户点了哪；api.status+respSnippet → 哪个接口挂了；js_error/console_error → 前端异常
   - `pickedElements[]`：用户亲手圈选的元素——**最强定位锚点**：
     - `selector`：CSS 路径（源码里搜 class/id 即可定位）
     - `html`：元素自身的 HTML 片段（属性/结构一目了然）
     - `ancestors[]`：从根到父的层级链（tag#id.cls）——直接告诉你在哪个结构位置
   - `behaviorEvents`：用户进站以来的完整操作历史（背景上下文）
   - 结合 pageUrl 到目标项目源码定位代码。
5. **修复**：在目标项目源码中修复；改完必须跑该项目的测试/构建验证。跑不了验证的（纯 UI 主观问题）不要标 verified=true。
6. **提交修复报告**（闭环核心，代替旧式 resolved 回写）：
   `submit_fix_report(feedback_id, current_story, root_cause, expected_stories, solution, verified=True)`
   - current_story（现状）：用户故事口吻——"作为下单用户，我点『提交订单』按钮没有任何反应，无法完成购买"
   - root_cause（本质原因）：代码级根因，精确到文件/函数/逻辑，例如"OrderForm.tsx 的 onSubmit 绑定在 useEffect 依赖数组缺失，导致事件处理器从未挂载"
   - expected_stories（未来期望）：**写满 5 条**用户故事，从不同角色/场景描述修复后的正确行为：
     1) 作为下单用户，点击『提交订单』后 1 秒内看到成功提示；
     2) 作为移动端用户，弱网下点击提交有 loading 态不会重复下单；
     3) 作为运营人员，后台能看到该笔订单的完整下单轨迹；
     4) 作为开发，提交失败时控制台有可定位的错误日志；
     5) 作为测试，可用『空购物车提交』边界用例回归验证此修复。
   - solution（解决方案）：改了什么文件什么逻辑、怎么验证的
   - 提交成功 → 状态自动 fixed、AI 验收自动 passed。verified=False 表示你没法自验，状态回 fixing 并说明。
7. **汇报**：输出处理摘要表：反馈ID / 项目 / 类型 / 优先级 / 根因一句话 / 期望故事数 / 验证方式。等开发+测试人工验收（他们全过后系统自动置 accepted）。

## 规则

- **只处理分配给你的项目**，不要跨项目改代码。
- **测试自测数据跳过**：内容含「测试/验证/自测/test/probe/诊断」等关键词、且无具体
  可复现问题描述的反馈，是开发/测试自测数据——`list_feedbacks` 拉取后直接跳过，
  不进入修复流程（可在后台筛选排除，或批量标记 wontfix）。
- 轨迹是用户侧视角，可能与代码事实不符——以代码为准，轨迹用来缩小范围。
- 一条反馈一个结论：要么修完提交报告，要么保持 pending_fix/fixing 并写清卡点（admin_note）。
- admin_note 写人话；报告字段才是给产品/测试看的正式交付物。
- P1 的 bug 优先级最高；hot 问题即使低优先级类型也建议当批次一起处理。
- 不要试图把 status 直接设为 accepted——系统会拒绝（403）；那是人工双验收的产物。
