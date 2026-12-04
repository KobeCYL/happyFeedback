"""SQLAlchemy ORM 模型（独立项目自包含版）—— 反馈插件全部表"""

from datetime import datetime

from sqlalchemy import (
    Column, String, Integer, Text, JSON, DateTime, Index, ForeignKey,
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import relationship

from .database import Base


class WidgetProjectModel(Base):
    """反馈插件-项目登记表（每个接入项目一行，SDK data-project-key 指向它）"""
    __tablename__ = "widget_project"

    id = Column(String(64), primary_key=True)
    project_key = Column(String(64), unique=True, nullable=False, index=True, comment="项目标识，SDK 标签 data-project-key 填它")
    name = Column(String(128), nullable=False, comment="显示名")
    allowed_origins = Column(JSON, nullable=True, comment="允许嵌入的来源白名单(list[str])，空=不限制")
    reward_points_per_feedback = Column(Integer, default=10, comment="每条有效反馈奖励积分")
    reward_requires_user = Column(Integer, default=1, comment="1=必须绑定 host_user_id 才发分")
    reward_callback_url = Column(String(512), nullable=True, comment="目标系统收奖回调地址(空=不发通知只记积分)")
    reward_callback_secret = Column(String(128), nullable=True, comment="回调 HMAC-SHA256 验签密钥")
    ragflow_chat_id = Column(String(128), nullable=True, comment="RAGFlow 问答助手ID，question 类反馈走它；空=当普通反馈收")
    enabled = Column(Integer, default=1, comment="1=启用 0=停用")
    capture_level = Column(String(16), default="user", comment="采集级别: user(常规)/test(重度: 录制+网络体+存储快照)")
    remark = Column(String(255), nullable=True, comment="备注")
    create_date = Column(DateTime, default=datetime.now, comment="创建时间")


class WidgetFeedbackModel(Base):
    """反馈插件-用户反馈记录（每条反馈一行）"""
    __tablename__ = "widget_feedback"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    feedback_type = Column(String(16), default="text", comment="反馈形态: text/voice(规划中)")
    problem_type = Column(String(16), default="other", comment="问题类型: bug/experience/suggestion/question/other")
    content = Column(Text, nullable=False, comment="用户描述原话")
    contact = Column(String(128), nullable=True, comment="选填联系方式")
    host_user_id = Column(String(128), nullable=True, index=True, comment="用户在目标项目里的ID，两边账本对账锚点")
    user_source = Column(String(16), nullable=True, comment="身份识别来源: manual/provider/endpoint/jwt/localstorage/global")
    reporter_role = Column(String(16), default="user", index=True, comment="反馈者角色: user(实际用户)/pm(产品经理)/tester(测试人员)")
    fingerprint = Column(String(64), nullable=True, index=True, comment="浏览器指纹(限流/匿名识别)")
    page_url = Column(String(512), nullable=True, comment="提交时所在页面")
    page_title = Column(String(255), nullable=True, comment="页面标题")
    user_agent = Column(String(255), nullable=True, comment="浏览器UA")
    viewport_width = Column(Integer, nullable=True, comment="窗口宽(画点击位置图用)")
    viewport_height = Column(Integer, nullable=True, comment="窗口高")
    trajectory_json = Column(JSON, nullable=True, comment="最近20s操作轨迹")
    event_count = Column(Integer, default=0, comment="轨迹事件数")
    picked_element = Column(JSON, nullable=True, comment="圈选的目标元素(旧字段=第一个): {tag,text,selector,rect{x,y,w,h百分比},pageUrl}")
    picked_elements = Column(JSON, nullable=True, comment="圈选的元素数组(≤5)，元素结构同 picked_element")
    session_id = Column(String(64), nullable=True, index=True, comment="SDK页面会话ID(关联会话行为流)")
    screenshot = Column(Text().with_variant(MEDIUMTEXT(), "mysql"), nullable=True,
                        comment="提交瞬间页面截图(dataURL jpeg, 测试阶段开启)")
    status = Column(String(16), default="pending_fix", index=True,
                    comment="pending_fix(待修复)/fixing(修复中)/fixed(修复完)/accepted(验收完)/wontfix/spam")
    priority = Column(String(2), default="P4", comment="优先级 P1~P4")
    hot = Column(Integer, default=0, comment="1=高频问题(同项目+类型+页面达到阈值)")
    reward_points = Column(Integer, default=0, comment="本条实发积分")
    fix_report = Column(JSON, nullable=True, comment="AI 修复报告: {currentStory,rootCause,expectedStories[],solution,verified}")
    ai_acceptance = Column(String(16), default="pending", index=True, comment="AI 验收: pending/passed/failed")
    dev_acceptance = Column(String(16), default="pending", index=True, comment="开发验收: pending/passed/failed")
    qa_acceptance = Column(String(16), default="pending", index=True, comment="测试验收: pending/passed/failed")
    capture_level = Column(String(16), default="user", comment="提交时生效的采集级别(user/test)快照")
    sdk_version = Column(String(16), nullable=True, comment="提交时的 SDK 版本（排查旧版缓存问题）")
    recording_path = Column(String(255), nullable=True, comment="会话录制文件相对路径(gzip rrweb json)")
    recording_bytes = Column(Integer, nullable=True, comment="录制文件字节数")
    recording_duration_ms = Column(Integer, nullable=True, comment="录制覆盖时长(毫秒)")
    recording_event_count = Column(Integer, nullable=True, comment="录制事件条数")
    recording_version = Column(String(8), nullable=True, comment="录制格式版本（v2=快照对齐分段）")
    fixed_at = Column(DateTime, nullable=True, comment="进入修复完的时间")
    accepted_at = Column(DateTime, nullable=True, comment="进入验收完的时间")
    answer_text = Column(Text, nullable=True, comment="咨询类 RAGFlow 回答存档")
    admin_note = Column(Text, nullable=True, comment="管理员/AI 回写说明(agent 自动加 [agent] 前缀)")
    ai_summary = Column(Text, nullable=True, comment="AI 自动分诊预留")
    ai_tags = Column(JSON, nullable=True, comment="AI 自动分诊预留")
    client_ip = Column(String(64), nullable=True, comment="提交者IP(限流/审计)")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="提交时间")

    __table_args__ = (
        Index("idx_widget_fb_project_type_page", "project_id", "problem_type", "page_url"),
    )


class WidgetPointLedgerModel(Base):
    """反馈插件-积分流水账本（每发一次分记一行，与目标系统账本对账）"""
    __tablename__ = "widget_point_ledger"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    feedback_id = Column(String(64), nullable=True, index=True, comment="因哪条反馈发分")
    host_user_id = Column(String(128), nullable=False, index=True, comment="发给谁(目标项目用户ID)")
    holder_contact = Column(String(128), nullable=True, comment="联系方式辅助核对")
    holder_fingerprint = Column(String(64), nullable=True, comment="浏览器指纹辅助核对")
    points = Column(Integer, nullable=False, comment="分值：正=发放 负=扣减(兑换)")
    balance_after = Column(Integer, nullable=False, comment="本笔发放后的余额快照(对账关键)")
    reason = Column(String(32), default="feedback_submitted", comment="feedback_submitted/redeem/...")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="时间")


class WidgetRewardEventModel(Base):
    """反馈插件-发奖通知投递记录（outbox，寄给目标系统的挂号信）"""
    __tablename__ = "widget_reward_event"

    id = Column(String(64), primary_key=True)
    event_id = Column(String(64), unique=True, nullable=False, comment="幂等键，目标系统按它去重防重复入账")
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    feedback_id = Column(String(64), nullable=True, index=True, comment="关联反馈")
    event_type = Column(String(32), default="reward.granted", comment="事件类型")
    payload = Column(JSON, nullable=True, comment="发出的完整内容")
    status = Column(String(16), default="pending", index=True, comment="pending/success/failed")
    attempts = Column(Integer, default=0, comment="已尝试次数")
    last_error = Column(Text, nullable=True, comment="最后一次失败原因")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="创建时间")
    update_date = Column(DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间")


class WidgetBehaviorEventModel(Base):
    """反馈插件-会话行为流（用户操作事件持续上报，AI 修复的历史背景）"""
    __tablename__ = "widget_behavior_event"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    session_id = Column(String(64), nullable=False, index=True, comment="SDK 页面会话ID")
    fingerprint = Column(String(64), nullable=True, index=True, comment="浏览器指纹")
    host_user_id = Column(String(128), nullable=True, index=True, comment="识别到的用户ID")
    page_url = Column(String(512), nullable=True, comment="事件发生页面")
    event_type = Column(String(16), nullable=False, comment="pageview/click/api/js_error/console_error")
    payload = Column(JSON, nullable=True, comment="事件内容(同轨迹事件schema)")
    client_ip = Column(String(64), nullable=True, comment="来源IP")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="事件时间")

    __table_args__ = (
        Index("idx_widget_behavior_session_time", "session_id", "create_date"),
        Index("idx_widget_behavior_proj_fp_time", "project_id", "fingerprint", "create_date"),
    )


class WidgetUserModel(Base):
    """后台成员账号（管理员/产品/开发/测试），登录管理后台用；project_ids 空=全部项目可见"""
    __tablename__ = "widget_user"

    id = Column(String(64), primary_key=True)
    username = Column(String(64), unique=True, nullable=False, index=True, comment="登录名")
    password_hash = Column(String(128), nullable=False, comment="bcrypt 哈希")
    display_name = Column(String(64), nullable=True, comment="显示名")
    role = Column(String(16), nullable=False, index=True, comment="admin/pm/dev/tester")
    project_ids = Column(JSON, nullable=True, comment="关联项目 id 数组；空/None=全部项目")
    enabled = Column(Integer, default=1, comment="1=启用 0=停用")
    last_login_at = Column(DateTime, nullable=True, comment="最近登录时间")
    create_date = Column(DateTime, default=datetime.now, comment="创建时间")


class WidgetFeedbackDiagnosticsModel(Base):
    """反馈级浏览器侧诊断附件（网络请求体摘要/console/存储快照，测试级采集），一条反馈一份"""
    __tablename__ = "widget_feedback_diagnostics"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    feedback_id = Column(String(64), nullable=False, unique=True, index=True, comment="绑定的反馈（一条一份）")
    trace_id = Column(String(64), nullable=True, index=True, comment="本次会话追踪ID(X-FB-Trace)")
    payload = Column(JSON, nullable=True, comment="诊断内容: {network[],console[],storage{}}，服务端清洗后")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="入库时间")


class WidgetHostDiagnosticModel(Base):
    """宿主后端诊断（宿主系统装钩子后按 X-FB-Trace 上报的日志/缓存片段）"""
    __tablename__ = "widget_host_diagnostic"

    id = Column(String(64), primary_key=True)
    project_id = Column(String(64), ForeignKey("widget_project.id"), nullable=False, index=True, comment="所属项目")
    trace_id = Column(String(64), nullable=False, index=True, comment="追踪ID(与 SDK 上报的 X-FB-Trace 对齐)")
    kind = Column(String(16), nullable=False, comment="log/cache")
    level = Column(String(16), nullable=True, comment="INFO/WARN/ERROR…")
    source = Column(String(255), nullable=True, comment="来源(模块/服务名)")
    message = Column(Text, nullable=True, comment="日志正文(截断+脱敏后)")
    data = Column(JSON, nullable=True, comment="结构化附加(缓存键/耗时等，白名单清洗后)")
    ts = Column(DateTime, nullable=False, comment="事件发生时间(宿主侧时钟)")
    create_date = Column(DateTime, default=datetime.now, index=True, comment="入库时间")

    __table_args__ = (
        Index("idx_widget_hostdiag_proj_trace_ts", "project_id", "trace_id", "ts"),
    )
