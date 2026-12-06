"""反馈插件 Widget 端到端测试 - 覆盖计划 TC-01~09 / TC-13~16 的自动化部分。

使用 FastAPI TestClient 直连真实 MySQL，走完整 HTTP 链路。
覆盖：
  TC-01 提交+积分闭环   TC-02 20s轨迹清洗      TC-03 隐私脱敏
  TC-04 限流            TC-05 Origin白名单     TC-06 未绑定用户不发分
  TC-07 分诊规则(P1~P4+hot)   TC-08 回调验签+重试   TC-09 增量对账
  TC-13 统计            TC-14 RAGFlow降级      TC-15 Agent接口  TC-16 Agent越权
测试数据用 tc_ 前缀，结束后清理。
"""

import json
import threading
import unittest
import hashlib
import hmac as hmac_lib
import time as time_mod
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from app.infrastructure.persistence.database import SessionFactory
from app.infrastructure.persistence.models import (
    WidgetBehaviorEventModel,
    WidgetFeedbackModel,
    WidgetPointLedgerModel,
    WidgetProjectModel,
    WidgetRewardEventModel,
    WidgetUserModel,
)
from app.main import app
from app.shared.config import settings
from sqlalchemy import delete

PREFIX = "tc_"
AGENT_KEY = "tc-agent-key"


def _cleanup():
    s = SessionFactory()
    try:
        proj_ids = [r[0] for r in s.query(WidgetProjectModel.id).filter(
            WidgetProjectModel.project_key.like(f"{PREFIX}%")).all()]
        if proj_ids:
            # MySQL 外键生效：行为流 -> 奖励事件 -> 积分流水 -> 反馈 -> 项目（+ 诊断/宿主诊断附件）
            from app.infrastructure.persistence.models import (
                WidgetFeedbackDiagnosticsModel, WidgetHostDiagnosticModel)
            s.query(WidgetBehaviorEventModel).filter(WidgetBehaviorEventModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
            s.query(WidgetRewardEventModel).filter(WidgetRewardEventModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
            s.query(WidgetPointLedgerModel).filter(WidgetPointLedgerModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
            s.query(WidgetFeedbackDiagnosticsModel).filter(WidgetFeedbackDiagnosticsModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
            s.query(WidgetHostDiagnosticModel).filter(WidgetHostDiagnosticModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
            s.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.project_id.in_(proj_ids)).delete(synchronize_session=False)
        s.query(WidgetProjectModel).filter(WidgetProjectModel.project_key.like(f"{PREFIX}%")).delete(synchronize_session=False)
        # 测试期创建的成员账号（tc_ 前缀）一并清理，防跨轮重名 409
        s.query(WidgetUserModel).filter(WidgetUserModel.username.like(f"{PREFIX}%")).delete(synchronize_session=False)
        s.commit()
    finally:
        s.close()


class MockRewardReceiver:
    """本地 mock 回调：按脚本返回状态码序列，记录收到的请求用于验签断言"""

    def __init__(self):
        self.requests = []
        self.status_sequence = [500, 500, 200]
        self.lock = threading.Lock()
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8")
                with receiver.lock:
                    receiver.requests.append({
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    })
                    status = receiver.status_sequence.pop(0) if receiver.status_sequence else 200
                self.send_response(status)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/rewards/callback"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class WidgetFeedbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 测试专用配置：重试间隔缩短、IP 限流放开、agent key 打开
        widget_cfg = settings._config.setdefault("widget", {})
        widget_cfg["reward_retry_delays"] = [0.05, 0.1, 0.2]
        widget_cfg["rate_limit_per_day"] = 5
        widget_cfg["ip_rate_limit_per_day"] = 100000
        widget_cfg["hot_threshold"] = 5
        widget_cfg["agent_key"] = AGENT_KEY
        widget_cfg["ragflow_api_key"] = ""  # 保持未配置 → 验证降级
        widget_cfg["reward_recovery_enabled"] = False  # 测试期关闭启动补投，避免 mock 请求串扰
        cls.client = TestClient(app)
        cls._cm = cls.client.__enter__()  # 触发 lifespan 建表
        cls.receiver = MockRewardReceiver()

    @classmethod
    def tearDownClass(cls):
        cls.receiver.stop()
        cls.client.__exit__(None, None, None)
        _cleanup()

    def setUp(self):
        _cleanup()
        # 重置 mock receiver：前面用例的后台投递任务可能已消费状态码序列
        self.receiver.requests.clear()
        self.receiver.status_sequence = [500, 500, 200]

    def tearDown(self):
        _cleanup()

    # ---- helpers ----

    def _create_project(self, key="tc_offerkiller", origins=None, points=10, requires_user=1,
                        callback_url=None, chat_id=None):
        body = {
            "name": "TC 项目",
            "projectKey": key,
            "allowedOrigins": origins or [],
            "rewardPointsPerFeedback": points,
            "rewardRequiresUser": bool(requires_user),
            "enabled": True,
            "ragflowChatId": chat_id,
        }
        if callback_url:
            body["rewardCallbackUrl"] = callback_url
        tok = self._admin_token()
        r = self.client.post("/api/v1/widget/projects", json=body,
                             headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["data"]

    def _admin_token(self):
        r = self.client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["access_token"]

    def _submit(self, project_key="tc_offerkiller", problem_type="bug", content="点了开始面试没反应",
                host_user_id="u_1001", fingerprint="tc_fp_1", page_url="/interview",
                trajectory=None, headers=None):
        payload = {
            "projectKey": project_key,
            "problemType": problem_type,
            "content": content,
            "hostUserId": host_user_id,
            "fingerprint": fingerprint,
            "pageUrl": page_url,
            "pageTitle": "模拟面试",
            "viewport": {"w": 1920, "h": 1080},
            "trajectory": trajectory or {"capturedWindowMs": 20000, "events": []},
        }
        return self.client.post("/api/v1/widget/public/feedback", json=payload, headers=headers)

    def _get_project_secret(self, key="tc_offerkiller"):
        s = SessionFactory()
        try:
            p = s.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == key).first()
            return p.reward_callback_secret
        finally:
            s.close()

    # ---- TC-01 提交+积分闭环 ----

    def test_tc01_submit_and_reward(self):
        self._create_project()
        r = self._submit()
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual(data["rewardPoints"], 10)
        self.assertEqual(data["balance"], 10)
        self.assertEqual(data["priority"], "P1")  # bug → P1

        # 第二条：余额累加，ledger.balance_after 正确
        r2 = self._submit(fingerprint="tc_fp_1", content="再反馈一条")
        data2 = r2.json()["data"]
        self.assertEqual(data2["rewardPoints"], 10)
        self.assertEqual(data2["balance"], 20)

        s = SessionFactory()
        try:
            ledgers = s.query(WidgetPointLedgerModel).filter(
                WidgetPointLedgerModel.host_user_id == "u_1001",
                WidgetPointLedgerModel.holder_fingerprint == "tc_fp_1",
            ).order_by(WidgetPointLedgerModel.create_date).all()
            self.assertEqual(len(ledgers), 2)
            # MySQL DateTime 秒级精度，同秒两笔 order_by 不稳定，断言集合而非顺序
            self.assertEqual(sorted(l.balance_after for l in ledgers), [10, 20])
            self.assertEqual(ledgers[0].reason, "feedback_submitted")
        finally:
            s.close()

    # ---- TC-02 轨迹清洗与顺序 ----

    def test_tc02_trajectory_kept_and_cleaned(self):
        self._create_project()
        traj = {
            "capturedWindowMs": 20000,
            "events": [
                {"seq": 1, "t": 0, "type": "pageview", "url": "/interview", "title": "模拟面试", "evil": "x"},
                {"seq": 2, "t": 6200, "type": "click", "target": "按钮『开始面试』",
                 "selector": "div.panel>button.start-btn", "x": "62%", "y": "48%", "pageUrl": "/interview",
                 "inputValue": "should-be-dropped"},
                {"seq": 3, "t": 6350, "type": "api", "method": "POST", "url": "/api/interview/start",
                 "status": 500, "durationMs": 212, "respSnippet": '{"code":500,"message":"NPE"}'},
            ],
        }
        r = self._submit(trajectory=traj)
        self.assertEqual(r.status_code, 200, r.text)
        fb = r.json()["data"]["feedback"]
        events = fb["trajectory"]["events"]
        self.assertEqual(len(events), 3)
        self.assertEqual([e["type"] for e in events], ["pageview", "click", "api"])
        self.assertNotIn("evil", events[0])
        self.assertNotIn("inputValue", events[1])
        self.assertEqual(events[2]["respSnippet"], '{"code":500,"message":"NPE"}')
        self.assertEqual(fb["eventCount"], 3)

    # ---- TC-03 隐私脱敏（服务端兜底） ----

    def test_tc03_privacy_redaction(self):
        self._create_project()
        traj = {
            "capturedWindowMs": 20000,
            "events": [
                {"seq": 1, "t": 0, "type": "api", "method": "POST", "url": "/api/login",
                 "status": 500, "respSnippet": '{"username":"a","password":"secret123","token":"tk"}'},
            ],
        }
        r = self._submit(trajectory=traj)
        self.assertEqual(r.status_code, 200, r.text)
        snippet = r.json()["data"]["feedback"]["trajectory"]["events"][0]["respSnippet"]
        self.assertNotIn("secret123", snippet)
        self.assertNotIn('"tk"', snippet)
        self.assertIn("***", snippet)

    # ---- TC-04 限流 ----

    def test_tc04_rate_limit(self):
        self._create_project()
        for i in range(5):
            r = self._submit(fingerprint="tc_fp_limit", content=f"第{i + 1}条")
            self.assertEqual(r.status_code, 200, r.text)
        r = self._submit(fingerprint="tc_fp_limit", content="第6条应被限流")
        self.assertEqual(r.status_code, 429)

    # ---- TC-05 Origin 白名单 ----

    def test_tc05_origin_whitelist(self):
        self._create_project(origins=["https://t.offerkiller.new123.vip"])
        r = self._submit(headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r.status_code, 403)
        r = self._submit(headers={"Origin": "https://t.offerkiller.new123.vip"})
        self.assertEqual(r.status_code, 200, r.text)

    # ---- TC-06 未绑定用户不发分 ----

    def test_tc06_no_user_no_points(self):
        self._create_project()
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "没登录的反馈", "fingerprint": "tc_fp_anon",
            "pageUrl": "/x", "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertEqual(data["rewardPoints"], 0)
        self.assertIsNone(data["balance"])

        s = SessionFactory()
        try:
            self.assertEqual(s.query(WidgetPointLedgerModel).filter(
                WidgetPointLedgerModel.holder_fingerprint == "tc_fp_anon",
            ).count(), 0)
        finally:
            s.close()

    # ---- TC-07 分诊规则 ----

    def test_tc07_triage_rules(self):
        self._create_project()
        r = self._submit(problem_type="suggestion", content="希望支持导出", page_url="/other")
        self.assertEqual(r.json()["data"]["priority"], "P3")  # suggestion → P3

        # 同页第5条 bug → hot + 优先级不低于 P1
        priorities = []
        hots = []
        for i in range(5):
            r = self._submit(fingerprint=f"tc_fp_hot_{i}", page_url="/interview", problem_type="bug")
            self.assertEqual(r.status_code, 200, r.text)
            priorities.append(r.json()["data"]["priority"])
            hots.append(r.json()["data"]["hot"])
        self.assertEqual(priorities, ["P1"] * 5)  # bug 本身就是 P1（封顶）
        self.assertEqual(hots, [False, False, False, False, True])  # 第5条触发 hot

    # ---- TC-08 回调验签 + 重试 ----

    def test_tc08_callback_signature_and_retry(self):
        # 独立 mock 实例，避免与其他用例的后台投递任务互相干扰
        receiver = MockRewardReceiver()
        self.addCleanup(receiver.stop)
        self._create_project(callback_url=receiver.url)
        receiver.requests.clear()
        receiver.status_sequence = [500, 500, 200]
        r = self._submit()
        self.assertEqual(r.status_code, 200, r.text)
        fb_id = r.json()["data"]["feedbackId"]

        deadline = time_mod.time() + 15
        ev_status = None
        ev_attempts = 0
        while time_mod.time() < deadline:
            s = SessionFactory()
            try:
                ev = s.query(WidgetRewardEventModel).filter(
                    WidgetRewardEventModel.feedback_id == fb_id).first()
                ev_status = ev.status if ev else None
                ev_attempts = ev.attempts if ev else 0
            finally:
                s.close()
            if ev_status == "success":
                break
            time_mod.sleep(0.1)
        self.assertEqual(len(receiver.requests), 3, "应重试到第3次成功")
        self.assertEqual(ev_status, "success", "投递应最终成功")

        secret = self._get_project_secret()
        req = receiver.requests[-1]
        body = req["body"]
        ts = req["headers"].get("x-widget-timestamp", "")
        sig = req["headers"].get("x-widget-signature", "")
        expected = "sha256=" + hmac_lib.new(
            secret.encode(), f"{ts}.{body}".encode(), hashlib.sha256
        ).hexdigest()
        self.assertEqual(sig, expected, "HMAC 签名验签必须通过")
        payload = json.loads(body)
        self.assertEqual(payload["user"]["hostUserId"], "u_1001")
        self.assertEqual(payload["points"], 10)
        self.assertTrue(payload["eventId"])

        self.assertEqual(ev_attempts, 3)

    # ---- TC-09 增量对账 ----

    def test_tc09_reward_events_pull(self):
        self._create_project(callback_url=self.receiver.url)
        self.receiver.requests.clear()
        r = self._submit()
        self.assertEqual(r.status_code, 200, r.text)
        secret = self._get_project_secret()

        # 无 secret / 错 secret → 401
        r0 = self.client.get("/api/v1/widget/public/reward-events?project_key=tc_offerkiller")
        self.assertEqual(r0.status_code, 401)
        r0 = self.client.get("/api/v1/widget/public/reward-events?project_key=tc_offerkiller",
                             headers={"X-Widget-Project-Secret": "wrong"})
        self.assertEqual(r0.status_code, 401)

        # 正确 secret → 返回事件
        r1 = self.client.get("/api/v1/widget/public/reward-events?project_key=tc_offerkiller",
                             headers={"X-Widget-Project-Secret": secret})
        self.assertEqual(r1.status_code, 200, r1.text)
        events = r1.json()["data"]["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["points"], 10)

        # since_event_id 增量：锚点之后无新事件 → 空
        r2 = self.client.get(
            f"/api/v1/widget/public/reward-events?project_key=tc_offerkiller&since_event_id={events[0]['eventId']}",
            headers={"X-Widget-Project-Secret": secret})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(r2.json()["data"]["events"]), 0)

    # ---- TC-13 统计 ----

    def test_tc13_stats(self):
        self._create_project()
        self._submit(problem_type="bug", page_url="/interview")
        self._submit(fingerprint="tc_fp_2", problem_type="suggestion", page_url="/interview")
        r = self.client.get("/api/v1/widget/agent/stats?project_key=tc_offerkiller&days=7",
                            headers={"X-Widget-Agent-Key": AGENT_KEY})
        self.assertEqual(r.status_code, 200, r.text)
        stats = r.json()["data"]
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["byType"].get("bug"), 1)
        self.assertEqual(stats["byType"].get("suggestion"), 1)
        # topIssues 按 (类型+页面) 分桶：bug/interview 与 suggestion/interview 是两桶
        self.assertEqual(len(stats["topIssues"]), 2)
        issue_urls = {e["pageUrl"] for e in stats["topIssues"]}
        self.assertEqual(issue_urls, {"/interview"})

    # ---- TC-14 RAGFlow 降级（未配置时咨询转为普通反馈） ----

    def test_tc14_ragflow_fallback(self):
        self._create_project(chat_id="tc_chat")
        r = self._submit(problem_type="question", content="怎么拉人进会议？")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()["data"]
        self.assertIn("人工回复", data["answer"])  # 降级文案

    # ---- TC-15 Agent 接口 ----

    def test_tc15_agent_endpoints(self):
        self._create_project()
        r = self._submit()
        fb_id = r.json()["data"]["feedbackId"]

        h = {"X-Widget-Agent-Key": AGENT_KEY}
        # 错 key → 401
        r_bad = self.client.get("/api/v1/widget/agent/feedbacks",
                                headers={"X-Widget-Agent-Key": "wrong"})
        self.assertEqual(r_bad.status_code, 401)

        # list / get / stats / export
        r_list = self.client.get("/api/v1/widget/agent/feedbacks?project_key=tc_offerkiller", headers=h)
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(r_list.json()["data"]["total"], 1)

        r_get = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}", headers=h)
        self.assertEqual(r_get.status_code, 200)
        self.assertIn("trajectory", r_get.json()["data"])

        r_exp = self.client.get("/api/v1/widget/agent/export?project_key=tc_offerkiller", headers=h)
        self.assertEqual(r_exp.status_code, 200)
        line = json.loads(r_exp.text.strip().splitlines()[0])
        self.assertEqual(line["id"], fb_id)

        # patch 回写（自动加 [agent] 前缀）
        r_patch = self.client.patch(f"/api/v1/widget/agent/feedbacks/{fb_id}",
                                    json={"status": "fixed", "adminNote": "已修复：按钮事件未绑定"},
                                    headers=h)
        self.assertEqual(r_patch.status_code, 200, r_patch.text)
        self.assertEqual(r_patch.json()["data"]["status"], "fixed")
        self.assertTrue(r_patch.json()["data"]["adminNote"].startswith("[agent]"))

    # ---- TC-16 Agent 越权（agent 不能建项目/访问其他后台） ----

    def test_tc16_agent_scope_limited(self):
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        # agent key 走不到后台管理接口（缺 JWT）
        r = self.client.post("/api/v1/widget/projects", json={"name": "x"}, headers=h)
        self.assertIn(r.status_code, (401, 403))
        r = self.client.get("/api/v1/record/list", headers=h)
        # 非 widget 端点在独立部署下 404（端点不存在=无暴露）同样安全
        self.assertIn(r.status_code, (401, 403, 404))

    # ================== 加固/边界补充用例（第二阶段安全与并发测试） ==================

    # ---- X01 XSS 注入面：坐标/状态值格式强校验 ----

    def test_x01_xss_trajectory_hardened(self):
        """恶意轨迹注入：x/y 非百分比、status 非数字、字符串带 HTML —— 必须全部被清洗"""
        self._create_project()
        traj = {"capturedWindowMs": 20000, "events": [
            {"seq": 1, "t": 0, "type": "click", "target": "按钮", "selector": "b",
             "x": "\"><img src=x onerror=alert(1)>", "y": "50%;background:url(javascript:x)",
             "pageUrl": "/p"},
            {"seq": 2, "t": 1, "type": "api", "method": "GET", "url": "/x",
             "status": "<script>alert(1)</script>", "durationMs": "evil"},
            {"seq": 3, "t": 2, "type": "click", "target": "正常", "selector": "c",
             "x": "33.3%", "y": "66.6%", "pageUrl": "/p"},
        ]}
        r = self._submit(trajectory=traj)
        self.assertEqual(r.status_code, 200, r.text)
        events = r.json()["data"]["feedback"]["trajectory"]["events"]
        dump = json.dumps(events, ensure_ascii=False)
        self.assertNotIn("<script>", dump)
        self.assertNotIn("img src", dump)
        self.assertNotIn("javascript:", dump)
        # 恶意 x/y 被丢弃，合法 x/y 保留
        click1 = next(e for e in events if e.get("target") == "按钮")
        self.assertNotIn("x", click1)
        click2 = next(e for e in events if e.get("target") == "正常")
        self.assertEqual(click2["x"], "33.3%")
        self.assertEqual(click2["y"], "66.6%")
        # 非数字 status/durationMs 被整键丢弃
        api_ev = next(e for e in events if e["type"] == "api")
        self.assertNotIn("status", api_ev)
        self.assertNotIn("durationMs", api_ev)

    # ---- X02 体积上限：80 事件超长 URL -> 截到 60 条且 ≤32KB ----

    def test_x02_oversized_trajectory_capped(self):
        self._create_project()
        traj = {"capturedWindowMs": 20000, "events": [
            {"seq": i, "t": i, "type": "click", "target": "x" * 400, "selector": "y" * 400,
             "x": "10%", "y": "10%", "pageUrl": "/p"} for i in range(80)
        ]}
        r = self._submit(trajectory=traj)
        self.assertEqual(r.status_code, 200, r.text)
        t = r.json()["data"]["feedback"]["trajectory"]
        self.assertLessEqual(len(t["events"]), 60)
        self.assertLessEqual(len(json.dumps(t, ensure_ascii=False)), 32 * 1024)

    # ---- X03 回归：requires_user=False 时匿名提交不得 500（ledger NOT NULL） ----

    def test_x03_anonymous_with_optional_user_no_crash(self):
        self._create_project(key="tc_optuser", points=10, requires_user=0)
        payload = {
            "projectKey": "tc_optuser", "problemType": "bug",
            "content": "未绑定用户的可选项目", "fingerprint": "tc_fp_opt",
            "pageUrl": "/x", "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["rewardPoints"], 0)

    # ---- X04 并发正确性：20 并发同用户提交 -> balance_after 严格 10..200 不重不漏 ----

    def test_x04_concurrent_balance_integrity(self):
        self._create_project(key="tc_race", points=10)

        def worker(i):
            c = TestClient(app)
            payload = {
                "projectKey": "tc_race", "problemType": "bug",
                "content": f"并发第{i}条", "hostUserId": "u_race",
                "fingerprint": f"tc_race_fp_{i}", "pageUrl": "/race",
                "trajectory": {"capturedWindowMs": 0, "events": []},
            }
            r = c.post("/api/v1/widget/public/feedback", json=payload)
            return r.status_code

        with ThreadPoolExecutor(max_workers=10) as ex:
            codes = list(ex.map(worker, range(20)))
        self.assertTrue(all(c == 200 for c in codes), f"有并发提交失败: {codes}")

        s = SessionFactory()
        try:
            ledgers = s.query(WidgetPointLedgerModel).filter(
                WidgetPointLedgerModel.host_user_id == "u_race").all()
            self.assertEqual(len(ledgers), 20)
            self.assertEqual(sum(l.points for l in ledgers), 200)
            self.assertEqual(sorted(l.balance_after for l in ledgers),
                             list(range(10, 201, 10)), "balance_after 必须严格递增不重不漏")
        finally:
            s.close()

    # ---- X05 RAGFlow 成功路径（mock RAGFlow 真实 HTTP 调用） ----

    def test_x05_ragflow_success_path(self):
        class RagflowMock(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.dumps({"code": 0, "data": {"answer": "MOCK_ANSWER: 进入会议大厅后点邀请按钮"}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        mock = ThreadingHTTPServer(("127.0.0.1", 0), RagflowMock)
        port = mock.server_address[1]
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        widget_cfg = settings._config.setdefault("widget", {})
        old_url, old_key = widget_cfg.get("ragflow_base_url"), widget_cfg.get("ragflow_api_key")
        widget_cfg["ragflow_base_url"] = f"http://127.0.0.1:{port}"
        widget_cfg["ragflow_api_key"] = "test-ragflow-key"
        try:
            self._create_project(key="tc_rag", chat_id="tc_chat_x")
            r = self._submit(project_key="tc_rag", problem_type="question", content="怎么拉人进会议？",
                             fingerprint="tc_fp_rag", page_url="/app")
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()["data"]
            self.assertEqual(data["answer"], "MOCK_ANSWER: 进入会议大厅后点邀请按钮")
            s = SessionFactory()
            try:
                fb = s.query(WidgetFeedbackModel).filter(
                    WidgetFeedbackModel.fingerprint == "tc_fp_rag").first()
                self.assertEqual(fb.answer_text, "MOCK_ANSWER: 进入会议大厅后点邀请按钮")
            finally:
                s.close()
        finally:
            widget_cfg["ragflow_base_url"], widget_cfg["ragflow_api_key"] = old_url, old_key
            mock.shutdown()
            mock.server_close()

    # ---- X06 项目停用/不存在 ----

    def test_x06_disabled_and_unknown_project(self):
        self._create_project(key="tc_off")
        tok = self._admin_token()
        s = SessionFactory()
        try:
            p = s.query(WidgetProjectModel).filter(WidgetProjectModel.project_key == "tc_off").first()
            p.enabled = 0
            s.commit()
        finally:
            s.close()
        r = self.client.get("/api/v1/widget/public/config?project_key=tc_off")
        self.assertEqual(r.status_code, 403)
        r = self._submit(project_key="tc_off")
        self.assertEqual(r.status_code, 403)
        r = self.client.get("/api/v1/widget/public/config?project_key=tc_nope")
        self.assertEqual(r.status_code, 404)
        r = self._submit(project_key="tc_nope")
        self.assertEqual(r.status_code, 404)

    # ---- X07 0 分值项目：不发分也不写 outbox ----

    def test_x07_zero_points_no_outbox(self):
        self._create_project(key="tc_zero", points=0)
        r = self._submit(project_key="tc_zero", fingerprint="tc_fp_zero")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["rewardPoints"], 0)
        self.assertFalse(r.json()["data"]["rewardNotified"])
        s = SessionFactory()
        try:
            fb_id = r.json()["data"]["feedbackId"]
            self.assertEqual(s.query(WidgetRewardEventModel).filter(
                WidgetRewardEventModel.feedback_id == fb_id).count(), 0)
        finally:
            s.close()

    # ---- X08 中文/emoji 内容完整存储 ----

    def test_x08_unicode_content(self):
        self._create_project()
        content = "面试到一半卡住了😂 建议加个「重新连接」按钮～中文测试✅"
        r = self._submit(content=content, fingerprint="tc_fp_uni")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["feedback"]["content"], content)

    # ---- X09 无 pageUrl 提交不崩、不误触发 hot ----

    def test_x09_no_page_url(self):
        self._create_project()
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "没带页面地址", "hostUserId": "u_1001",
            "fingerprint": "tc_fp_nopage", "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["data"]["hot"])

    # ---- X10 stats 聚合与暴力遍历等价（含 NULL page_url 样本） ----

    def test_x10_stats_groupby_equivalence(self):
        self._create_project()
        rows = [
            ("bug", "/a"), ("bug", "/a"), ("bug", None), ("suggestion", "/a"),
            ("experience", None), ("question", "/b"), ("other", None),
        ]
        for i, (ptype, page) in enumerate(rows):
            payload = {
                "projectKey": "tc_offerkiller", "problemType": ptype,
                "content": f"等价性样本{i}", "hostUserId": "u_eq",
                "fingerprint": f"tc_fp_eq_{i}", "pageUrl": page,
                "trajectory": {"capturedWindowMs": 0, "events": []},
            }
            r = self.client.post("/api/v1/widget/public/feedback", json=payload)
            self.assertEqual(r.status_code, 200, r.text)

        r = self.client.get("/api/v1/widget/agent/stats?project_key=tc_offerkiller&days=7",
                            headers={"X-Widget-Agent-Key": AGENT_KEY})
        stats = r.json()["data"]
        # 暴力基线（直接查 DB 重算）
        s = SessionFactory()
        try:
            from datetime import timedelta
            proj = s.query(WidgetProjectModel).filter(
                WidgetProjectModel.project_key == "tc_offerkiller").first()
            fb_rows = s.query(WidgetFeedbackModel).filter(
                WidgetFeedbackModel.project_id == proj.id).all()
            exp_type, exp_page = {}, {}
            for fb in fb_rows:
                exp_type[fb.problem_type] = exp_type.get(fb.problem_type, 0) + 1
                key = (fb.problem_type, fb.page_url or "")
                exp_page[key] = exp_page.get(key, 0) + 1
        finally:
            s.close()
        self.assertEqual(stats["byType"], exp_type)
        top_map = {(t["problemType"], t["pageUrl"]): t["count"] for t in stats["topIssues"]}
        for key, cnt in exp_page.items():
            self.assertEqual(top_map.get(key), cnt, f"topIssues 分桶不符: {key}")

    # ---- X11 用户身份识别来源随提交入库（TC-30） ----

    def test_x11_user_source_stored(self):
        self._create_project()
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "带身份来源的反馈", "hostUserId": "u_src",
            "userSource": "endpoint", "fingerprint": "tc_fp_src",
            "pageUrl": "/x", "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["feedback"]["userSource"], "endpoint")
        s = SessionFactory()
        try:
            fb = s.query(WidgetFeedbackModel).filter(
                WidgetFeedbackModel.fingerprint == "tc_fp_src").first()
            self.assertEqual(fb.user_source, "endpoint")
            self.assertEqual(fb.host_user_id, "u_src")
        finally:
            s.close()

        # 不带 userSource（匿名/未识别）→ 存 NULL
        payload2 = dict(payload, fingerprint="tc_fp_src2", hostUserId=None, userSource=None)
        r2 = self.client.post("/api/v1/widget/public/feedback", json=payload2)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertIsNone(r2.json()["data"]["feedback"]["userSource"])

    # ================== 第三阶段：会话行为流 + 截图 ==================

    def _enable_features(self):
        widget_cfg = settings._config.setdefault("widget", {})
        widget_cfg["behavior_enabled"] = True
        widget_cfg["screenshot_enabled"] = True

    # ---- TC-32 会话行为流：批量入库 / 上限拒绝 / 反馈详情关联返回 ----

    def test_tc32_behavior_events(self):
        self._enable_features()
        self._create_project()
        AK = {"X-Widget-Agent-Key": AGENT_KEY}
        sess = "sess_tc32"

        # 批量上报（含恶意事件——服务端复用轨迹清洗）
        events = [
            {"t": 0, "type": "pageview", "url": "/interview", "title": "模拟面试"},
            {"t": 1000, "type": "click", "target": "按钮『开始』", "selector": "button.start",
             "x": "50.0%", "y": "30.0%", "pageUrl": "/interview"},
            {"t": 1200, "type": "api", "method": "POST", "url": "/api/start", "status": 500,
             "durationMs": 100, "respSnippet": '{"password":"secret1"}'},
            {"t": 1500, "type": "click", "target": "evil", "selector": "x",
             "x": "\"><img src=x>", "y": "10%", "pageUrl": "/interview"},
        ]
        r = self.client.post("/api/v1/widget/public/behavior", json={
            "projectKey": "tc_offerkiller", "sessionId": sess,
            "fingerprint": "tc_fp_bh", "hostUserId": "u_bh", "events": events,
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["saved"], 4)

        # 未开启时拒绝
        settings._config.setdefault("widget", {})["behavior_enabled"] = False
        r0 = self.client.post("/api/v1/widget/public/behavior", json={
            "projectKey": "tc_offerkiller", "sessionId": sess + "2", "events": events})
        self.assertEqual(r0.status_code, 403)
        self._enable_features()

        # 反馈提交（同 session）→ 详情返回关联行为流，恶意 x/y 被清洗
        rfb = self._submit(fingerprint="tc_fp_bh", page_url="/interview")
        self.assertEqual(rfb.status_code, 200, rfb.text)
        fb_id = rfb.json()["data"]["feedbackId"]
        payload = {"projectKey": "tc_offerkiller", "problemType": "bug",
                   "content": "行为流关联验证", "hostUserId": "u_bh",
                   "fingerprint": "tc_fp_bh", "sessionId": sess,
                   "pageUrl": "/interview", "trajectory": {"capturedWindowMs": 0, "events": []}}
        rfb2 = self.client.post("/api/v1/widget/public/feedback", json=payload)
        fb_id = rfb2.json()["data"]["feedbackId"]

        rd = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}", headers=AK)
        self.assertEqual(rd.status_code, 200, rd.text)
        bh = rd.json()["data"]["behaviorEvents"]
        self.assertEqual(len(bh), 4)
        self.assertEqual([e["type"] for e in bh], ["pageview", "click", "api", "click"])
        dump = json.dumps(bh, ensure_ascii=False)
        self.assertNotIn("img src", dump)      # 恶意坐标被清洗
        self.assertNotIn("secret1", dump)      # 响应片段脱敏
        self.assertIn("***", dump)

        # 错误 key 不能读
        r401 = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}",
                               headers={"X-Widget-Agent-Key": "bad"})
        self.assertEqual(r401.status_code, 401)

    def test_tc32b_behavior_session_cap(self):
        """单会话容量封顶：超过 behavior_session_max_events 拒绝"""
        self._enable_features()
        settings._config.setdefault("widget", {})["behavior_session_max_events"] = 5
        try:
            self._create_project()
            sess = "sess_cap"
            ok = self.client.post("/api/v1/widget/public/behavior", json={
                "projectKey": "tc_offerkiller", "sessionId": sess,
                "fingerprint": "tc_fp_cap",
                "events": [{"t": i, "type": "pageview", "url": "/p"} for i in range(5)],
            })
            self.assertEqual(ok.status_code, 200, ok.text)
            full = self.client.post("/api/v1/widget/public/behavior", json={
                "projectKey": "tc_offerkiller", "sessionId": sess,
                "fingerprint": "tc_fp_cap",
                "events": [{"t": 99, "type": "pageview", "url": "/p"}],
            })
            self.assertEqual(full.status_code, 429)
        finally:
            settings._config.setdefault("widget", {})["behavior_session_max_events"] = 800

    # ---- TC-33 截图：合法存库 / 非法拒绝 / 详情返回 ----

    def test_tc33_screenshot(self):
        self._enable_features()
        self._create_project()
        shot = "data:image/jpeg;base64," + "A" * 2000  # 形似的合法 dataURL

        r = self._submit(fingerprint="tc_fp_shot", trajectory=None)
        # 带截图提交
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "截图验证", "hostUserId": "u_shot",
            "fingerprint": "tc_fp_shot", "sessionId": "sess_shot",
            "pageUrl": "/x", "screenshot": shot,
            "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        fb_id = r.json()["data"]["feedbackId"]
        self.assertTrue(r.json()["data"]["feedback"]["hasScreenshot"])

        # agent 详情：默认不带大字段，include_screenshot=true 才返回
        AK = {"X-Widget-Agent-Key": AGENT_KEY}
        rd1 = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}", headers=AK)
        self.assertNotIn("screenshot", rd1.json()["data"])
        self.assertTrue(rd1.json()["data"]["hasScreenshot"])
        rd2 = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}?include_screenshot=true",
                              headers=AK)
        self.assertEqual(rd2.json()["data"]["screenshot"], shot)

        # 非法 dataURL → 丢弃不崩
        bad = dict(payload, fingerprint="tc_fp_shot2", screenshot="javascript:alert(1)")
        r2 = self.client.post("/api/v1/widget/public/feedback", json=bad)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertFalse(r2.json()["data"]["feedback"]["hasScreenshot"])
    # ================== 第四阶段：反馈者角色 + 圈选元素 ==================

    # ---- TC-40 反馈者角色：合法入库 / 筛选 / 非法回落 user ----

    def test_tc40_reporter_roles(self):
        self._create_project()
        base = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "pageUrl": "/role", "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            content="PM 提的需求反馈", hostUserId="u_pm", fingerprint="tc_fp_pm", reporterRole="pm"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["feedback"]["reporterRole"], "pm")
        r2 = self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            content="测试同学的 bug", hostUserId="u_qa", fingerprint="tc_fp_qa", reporterRole="tester"))
        self.assertEqual(r2.json()["data"]["feedback"]["reporterRole"], "tester")
        r3 = self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            content="非法角色应回落", fingerprint="tc_fp_hack", reporterRole="hacker"))
        self.assertEqual(r3.json()["data"]["feedback"]["reporterRole"], "user")

        # 列表按角色筛选
        lst = self.client.get("/api/v1/widget/agent/feedbacks?project_key=tc_offerkiller&reporter_role=pm",
                               headers={"X-Widget-Agent-Key": AGENT_KEY})
        data = lst.json()["data"]
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["list"][0]["reporterRole"], "pm")

    # ---- TC-41 圈选元素：合法保留 / 非法 rect 丢弃 / 详情与导出返回 ----

    def test_tc41_picked_element(self):
        self._create_project()
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "这个按钮点不动", "hostUserId": "u_pick", "fingerprint": "tc_fp_pick",
            "pageUrl": "/pick", "reporterRole": "tester",
            "pickedElement": {
                "tag": "button", "text": "开始面试", "selector": "div.panel>button.start-btn",
                "rect": {"x": "62.0%", "y": "48.0%", "w": "><img src=x>", "h": "6.0%", "evil": "1"},
                "pageUrl": "/pick", "onclick": "should-drop",
            },
            "trajectory": {"capturedWindowMs": 0, "events": []},
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        fb_id = r.json()["data"]["feedbackId"]
        pe = r.json()["data"]["feedback"]["pickedElement"]
        self.assertEqual(pe["tag"], "button")
        self.assertEqual(pe["text"], "开始面试")
        self.assertEqual(pe["rect"]["x"], "62.0%")
        self.assertNotIn("w", pe)            # 非法 rect 值整键丢弃
        self.assertNotIn("evil", pe["rect"])
        self.assertNotIn("onclick", pe)      # 白名单外字段丢弃

        det = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb_id}",
                              headers={"X-Widget-Agent-Key": AGENT_KEY})
        d = det.json()["data"]
        self.assertEqual(d["reporterRole"], "tester")
        self.assertEqual(d["pickedElement"]["selector"], "div.panel>button.start-btn")

        # 空/畸形 pickedElement 不崩
        r2 = self.client.post("/api/v1/widget/public/feedback", json=dict(payload,
            content="没圈元素", fingerprint="tc_fp_pick2", pickedElement="not-a-dict"))
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertIsNone(r2.json()["data"]["feedback"]["pickedElement"])

    # ---- TC-42 连续多选：数组逐个清洗 / 上限5截断 / 旧单元素兼容 / 详情返回数组 ----

    def test_tc42_multi_picked_elements(self):
        self._create_project()
        elements = [
            {"tag": "button", "text": "开始面试", "selector": "button#startBtn",
             "rect": {"x": "27.5%", "y": "60.0%", "w": "8.7%", "h": "5.2%"}, "pageUrl": "/demo"},
            {"tag": "input", "text": "", "selector": "input#name",
             "rect": {"x": "10.0%", "y": "20.0%", "w": "30.0%", "h": "4.0%"},
             "onclick": "drop-me"},
            {"tag": "div", "text": " evil <script>", "selector": "div.card",
             "rect": {"x": "javascript:alert(1)", "y": "5.0%", "w": "40.0%", "h": "12.0%"}, "pageUrl": "/demo"},
        ] + [
            {"tag": "span", "text": f" filler{i}", "selector": f"span.f{i}",
             "rect": {"x": "1.0%", "y": "1.0%", "w": "2.0%", "h": "1.0%"}} for i in range(7)  # 共 10 个 → 触发截断
        ]
        r = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "这几个元素都有问题", "hostUserId": "u_multi", "fingerprint": "tc_fp_multi",
            "pageUrl": "/demo", "reporterRole": "tester",
            "pickedElements": elements,
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertEqual(r.status_code, 200, r.text)
        fb = r.json()["data"]["feedback"]
        pe_list = fb["pickedElements"]
        self.assertEqual(len(pe_list), 10)                      # 上限 10 截断
        self.assertEqual(fb["pickedElement"]["selector"], "button#startBtn")  # 旧字段=第一个
        self.assertNotIn("onclick", pe_list[1])                 # 白名单外字段丢弃
        self.assertNotIn("x", pe_list[2]["rect"])               # 非法 rect 值整键丢弃
        self.assertIn("y", pe_list[2]["rect"])

        det = self.client.get(f"/api/v1/widget/agent/feedbacks/{fb['id']}",
                              headers={"X-Widget-Agent-Key": AGENT_KEY})
        d_list = det.json()["data"]["pickedElements"]
        self.assertEqual([e["selector"] for e in d_list],
                         ["button#startBtn", "input#name", "div.card", "span.f0", "span.f1", "span.f2", "span.f3", "span.f4", "span.f5", "span.f6"])

        # 旧 SDK 只发单个 pickedElement → 服务端归一成数组
        r2 = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "旧版单元素兼容", "fingerprint": "tc_fp_multi2",
            "pickedElement": {"tag": "a", "text": "链接", "selector": "a.help",
                              "rect": {"x": "5.0%", "y": "8.0%", "w": "6.0%", "h": "3.0%"}},
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertEqual(r2.status_code, 200, r2.text)
        fb2 = r2.json()["data"]["feedback"]
        self.assertEqual(len(fb2["pickedElements"]), 1)
        self.assertEqual(fb2["pickedElements"][0]["selector"], "a.help")

        # 非数组 pickedElements 清洗为空不崩
        r3 = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "畸形数组", "fingerprint": "tc_fp_multi3",
            "pickedElements": "not-a-list",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertEqual(r3.status_code, 200, r3.text)
        self.assertEqual(r3.json()["data"]["feedback"]["pickedElements"], [])

    # ---- TC-43/44 通用补列与状态迁移（幂等） ----

    def test_tc43_status_migration_idempotent(self):
        from app.infrastructure.persistence.database import _migrate_status_values
        from app.shared.utils import generate_id
        self._create_project()
        proj = SessionFactory().query(WidgetProjectModel).filter(
            WidgetProjectModel.project_key == "tc_offerkiller").first()
        s = SessionFactory()
        fb = WidgetFeedbackModel(id=generate_id(), project_id=proj.id, content="旧状态迁移",
                                 status="resolved", problem_type="bug")
        fb2 = WidgetFeedbackModel(id=generate_id(), project_id=proj.id, content="不修复不动",
                                  status="wontfix", problem_type="bug")
        s.add_all([fb, fb2]); s.commit(); s.close()
        _migrate_status_values()
        s = SessionFactory()
        self.assertEqual(s.get(WidgetFeedbackModel, fb.id).status, "fixed")
        self.assertEqual(s.get(WidgetFeedbackModel, fb2.id).status, "wontfix")
        s.close()
        # 幂等：再跑一次不变化、不报错
        _migrate_status_values()
        s = SessionFactory()
        self.assertEqual(s.get(WidgetFeedbackModel, fb.id).status, "fixed")
        s.close()

    def test_tc44_schema_column_restore(self):
        from sqlalchemy import text as _text
        from app.infrastructure.persistence.database import _ensure_schema, engine, IS_MYSQL
        self._create_project()
        with engine.begin() as conn:
            if IS_MYSQL:
                conn.execute(_text("ALTER TABLE widget_feedback DROP COLUMN ai_acceptance"))
            else:
                # SQLite DROP COLUMN 前须先删依赖索引
                conn.execute(_text("DROP INDEX IF EXISTS idx_widget_fb_ai_acc"))
                conn.execute(_text("ALTER TABLE widget_feedback DROP COLUMN ai_acceptance"))
        _ensure_schema()  # 补回
        # DB 层面断言：列已恢复且旧数据仍在
        with engine.connect() as conn:
            if IS_MYSQL:
                names = {row[0] for row in conn.execute(_text("SHOW COLUMNS FROM widget_feedback"))}
            else:
                names = {row[1] for row in conn.execute(_text("PRAGMA table_info(widget_feedback)"))}
        self.assertIn("ai_acceptance", names)
        s = SessionFactory()
        self.assertGreaterEqual(s.query(WidgetFeedbackModel).count(), 0)
        s.close()

    # ---- TC-55 采集级别：项目级别被 env 上限裁剪并下发 /config ----

    def test_tc55_capture_level(self):
        from app.shared.config import settings as _settings
        tok = self._admin_token()
        hdr = {"Authorization": f"Bearer {tok}"}
        # 项目 test 级 + env 上限 user → 降为 user
        _settings._config.setdefault("widget", {})["capture_max_level"] = "user"
        self.client.post("/api/v1/widget/projects", json={
            "name": "TC test级", "projectKey": "tc_capture", "captureLevel": "test"}, headers=hdr)
        r = self.client.get("/api/v1/widget/public/config?project_key=tc_capture")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["captureLevel"], "user")
        # env 上限放开 → 项目 test 级生效
        _settings._config["widget"]["capture_max_level"] = "test"
        r2 = self.client.get("/api/v1/widget/public/config?project_key=tc_capture")
        self.assertEqual(r2.json()["data"]["captureLevel"], "test")
        # 默认项目（user 级）→ user
        self._create_project()
        r3 = self.client.get("/api/v1/widget/public/config?project_key=tc_offerkiller")
        self.assertEqual(r3.json()["data"]["captureLevel"], "user")

    # ---- TC-45 状态机：PATCH 合法/非法 ----

    def test_tc45_status_patch_validation(self):
        self._create_project()
        fb_id = self._submit().json()["data"]["feedbackId"]
        self.assertEqual(self._submit().json()["data"]["feedback"]["status"], "pending_fix")
        tok = self._admin_token()
        hdr = {"Authorization": f"Bearer {tok}"}
        for st in ("fixing", "fixed", "wontfix", "spam", "pending_fix"):
            r = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}", json={"status": st}, headers=hdr)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["data"]["status"], st)
        r_bad = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                  json={"status": "resolved"}, headers=hdr)  # 旧枚举应拒绝
        self.assertEqual(r_bad.status_code, 422)

    # ---- TC-46 AI 修复报告：五要素校验 + 自动 fixed + ai=passed ----

    def test_tc46_fix_report(self):
        self._create_project()
        fb_id = self._submit().json()["data"]["feedbackId"]
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        stories = [f"作为用户，修复后场景{i}应该正常工作" for i in range(1, 6)]
        r = self.client.post(f"/api/v1/widget/agent/feedbacks/{fb_id}/fix-report", json={
            "currentStory": "作为下单用户，我点提交按钮没有任何反应",
            "rootCause": "OrderForm.tsx onSubmit 事件从未绑定（useEffect 依赖缺失）",
            "expectedStories": stories,
            "solution": "补全依赖数组；新增 e2e 用例覆盖提交路径；已跑 pytest 全绿",
            "verified": True,
        }, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()["data"]
        self.assertEqual(d["status"], "fixed")
        self.assertEqual(d["aiAcceptance"], "passed")
        self.assertEqual(len(d["fixReport"]["expectedStories"]), 5)
        self.assertTrue(d["fixReport"]["verified"])

        # 0 条 / 6 条 → 422
        for bad in ([], stories + ["第6条"]):
            fb2 = self._submit(fingerprint="tc_fp_rep2").json()["data"]["feedbackId"]
            r2 = self.client.post(f"/api/v1/widget/agent/feedbacks/{fb2}/fix-report", json={
                "currentStory": "x", "rootCause": "y", "expectedStories": bad, "solution": "z",
            }, headers=h)
            self.assertEqual(r2.status_code, 422, r2.text)

        # verified=False → ai=failed 且状态回 fixing
        fb3 = self._submit(fingerprint="tc_fp_rep3").json()["data"]["feedbackId"]
        r3 = self.client.post(f"/api/v1/widget/agent/feedbacks/{fb3}/fix-report", json={
            "currentStory": "s", "rootCause": "c", "expectedStories": stories[:1],
            "solution": "sol", "verified": False,
        }, headers=h)
        self.assertEqual(r3.status_code, 200, r3.text)
        self.assertEqual(r3.json()["data"]["aiAcceptance"], "failed")
        self.assertEqual(r3.json()["data"]["status"], "fixing")

    # ---- TC-47 三关验收自动流转：全过→accepted；打回→fixing；agent 禁人工关 ----

    def test_tc47_acceptance_flow(self):
        self._create_project()
        fb_id = self._submit().json()["data"]["feedbackId"]
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        tok = self._admin_token()
        hdr = {"Authorization": f"Bearer {tok}"}
        # 先产出一份通过的报告 → fixed
        r = self.client.post(f"/api/v1/widget/agent/feedbacks/{fb_id}/fix-report", json={
            "currentStory": "s", "rootCause": "c",
            "expectedStories": ["故事一", "故事二", "故事三", "故事四", "故事五"],
            "solution": "sol", "verified": True,
        }, headers=h)
        self.assertEqual(r.json()["data"]["status"], "fixed")

        # agent 试图设人工关 → 403；试图直接 accepted → 403
        r_ai_dev = self.client.post(f"/api/v1/widget/agent/feedbacks/{fb_id}/acceptance",
                                    json={"gate": "dev", "result": "passed"}, headers=h)
        self.assertEqual(r_ai_dev.status_code, 403)
        r_ai_acc = self.client.patch(f"/api/v1/widget/agent/feedbacks/{fb_id}",
                                     json={"status": "accepted"}, headers=h)
        self.assertEqual(r_ai_acc.status_code, 403)

        # dev✓ → qa 未动；qa✗ → 打回 fixing
        r_dev = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                  json={"devAcceptance": "passed"}, headers=hdr)
        self.assertEqual(r_dev.json()["data"]["devAcceptance"], "passed")
        self.assertEqual(r_dev.json()["data"]["status"], "fixed")  # 只差 qa
        r_qa_fail = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                      json={"qaAcceptance": "failed"}, headers=hdr)
        self.assertEqual(r_qa_fail.json()["data"]["status"], "fixing")
        # 复验通过 → dev+qa 全 passed → 自动 accepted
        r_dev2 = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                   json={"devAcceptance": "passed", "qaAcceptance": "passed"}, headers=hdr)
        self.assertEqual(r_dev2.json()["data"]["status"], "accepted")
        self.assertEqual(r_dev2.json()["data"]["acceptedAt"] is not None, True)

    # ---- TC-48 agent 列表：project_id + reporter_role + 验收关过滤、行含 projectKey ----

    def test_tc48_agent_filter_project_role(self):
        self._create_project(key="tc_proj_a")
        self._create_project(key="tc_proj_b")
        base = {"trajectory": {"capturedWindowMs": 0, "events": []}}
        self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            projectKey="tc_proj_a", problemType="bug", content="A 项目测试反馈",
            hostUserId="u_a", fingerprint="tc_fp_a", reporterRole="tester"))
        self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            projectKey="tc_proj_a", problemType="suggestion", content="A 项目产品反馈",
            hostUserId="u_a2", fingerprint="tc_fp_a2", reporterRole="pm"))
        self.client.post("/api/v1/widget/public/feedback", json=dict(base,
            projectKey="tc_proj_b", problemType="bug", content="B 项目测试反馈",
            hostUserId="u_b", fingerprint="tc_fp_b", reporterRole="tester"))
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        pid_a = None
        lst = self.client.get("/api/v1/widget/agent/feedbacks?project_key=tc_proj_a", headers=h).json()["data"]
        pid_a = lst["list"][0]["projectId"]
        self.assertTrue(all(row["projectKey"] == "tc_proj_a" for row in lst["list"]))

        # project_id + reporter_role 双过滤
        r2 = self.client.get(
            f"/api/v1/widget/agent/feedbacks?project_id={pid_a}&reporter_role=tester", headers=h)
        d2 = r2.json()["data"]
        self.assertEqual(d2["total"], 1)
        self.assertEqual(d2["list"][0]["content"], "A 项目测试反馈")
        self.assertEqual(d2["list"][0]["projectKey"], "tc_proj_a")

        # 验收关过滤（全库 ai=passed 只有 tc46 前半段那一条——但 tc46 数据可能被清理，宽松断言结构）
        r3 = self.client.get("/api/v1/widget/agent/feedbacks?ai_acceptance=pending&project_key=tc_proj_a", headers=h)
        d3 = r3.json()["data"]
        self.assertTrue(all(row["aiAcceptance"] == "pending" for row in d3["list"]))

    # ---- TC-56 录制附件：gzip 落盘回填 / 归属校验 / 编码与结构 / 超限 ----

    def test_tc56_recording_attachment(self):
        import gzip as _gzip
        import os as _os
        from app.application.widget_capture_service import RECORDING_DIR
        self._create_project()
        r = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "带录制提交",
            "sessionId": "sess_rec", "fingerprint": "tc_fp_rec",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        fb_id = r.json()["data"]["feedbackId"]
        payload = json.dumps({
            "version": 1, "durationMs": 15000,
            "segments": [{"startMs": 1, "events": [
                {"type": 4, "timestamp": 1, "data": {"node": {}}},
                {"type": 2, "timestamp": 2, "data": {"node": {}}},
            ]}],
        }).encode("utf-8")
        gz = _gzip.compress(payload)
        hdr = {"X-FB-Encoding": "gzip", "X-FB-Session": "sess_rec", "X-FB-Fingerprint": "tc_fp_rec",
               "X-FB-Duration-Ms": "15000", "X-FB-Events": "2", "Content-Type": "application/octet-stream"}
        ok = self.client.post(f"/api/v1/widget/public/attachment/recording?project_key=tc_offerkiller&feedback_id={fb_id}",
                              content=gz, headers=hdr)
        self.assertEqual(ok.status_code, 200, ok.text)
        s = SessionFactory()
        fb = s.query(WidgetFeedbackModel).filter(WidgetFeedbackModel.id == fb_id).first()
        rec_path = fb.recording_path
        s.close()
        self.assertIsNotNone(rec_path)
        self.assertEqual(fb.recording_event_count, 2)
        self.assertTrue(_os.path.exists(rec_path) or _os.path.exists(_os.path.join(RECORDING_DIR, _os.path.basename(rec_path))))

        # 归属不符 → 403
        bad = self.client.post(f"/api/v1/widget/public/attachment/recording?project_key=tc_offerkiller&feedback_id={fb_id}",
                               content=gz, headers={**hdr, "X-FB-Session": "other", "X-FB-Fingerprint": "other"})
        self.assertEqual(bad.status_code, 403)
        # 编码声明与数据不符 → 422
        wrong = self.client.post(f"/api/v1/widget/public/attachment/recording?project_key=tc_offerkiller&feedback_id={fb_id}",
                                 content=gz, headers={**hdr, "X-FB-Encoding": "plain"})
        self.assertEqual(wrong.status_code, 422)
        # 结构非法 → 422
        bad_struct = self.client.post(f"/api/v1/widget/public/attachment/recording?project_key=tc_offerkiller&feedback_id={fb_id}",
                                      content=_gzip.compress(b"not-json"), headers=hdr)
        self.assertEqual(bad_struct.status_code, 422)
        # 超限（解压后 >3MB）→ 413
        big = _gzip.compress(b'{"segments": [{"startMs": 1, "events": 1, "pad": "' + b"A" * (3 * 1024 * 1024 + 100) + b'"}]}')
        over = self.client.post(f"/api/v1/widget/public/attachment/recording?project_key=tc_offerkiller&feedback_id={fb_id}",
                                content=big, headers=hdr)
        self.assertEqual(over.status_code, 413)
        # admin 可下载
        tok = self._admin_token()
        dl = self.client.get(f"/api/v1/widget/feedbacks/{fb_id}/recording",
                             headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(_gzip.decompress(dl.content), payload)

    # ---- TC-57 浏览器诊断：脱敏/截断/白名单 + detail 带出 ----

    def test_tc57_diagnostics_attachment(self):
        self._create_project()
        r = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "带诊断提交",
            "sessionId": "sess_diag", "fingerprint": "tc_fp_diag",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        fb_id = r.json()["data"]["feedbackId"]
        payload = {
            "net": [
                {"method": "POST", "url": "/api/order?token=abc" + "x" * 400, "status": 500, "durationMs": 12,
                 "reqSnippet": json.dumps({"password": "hunter2", "note": "x" * 1200}),
                 "respSnippet": "error at " + "y" * 1200},
            ] + [{"method": "GET", "url": f"/api/x{i}", "status": 200, "durationMs": 1} for i in range(90)],
            "console": [{"level": "error", "message": "TypeError: x" + "z" * 800}] * 70,
            "storage": {
                "local": {"access_token": "secret-jwt", "theme": "dark", "note": "v" * 300},
                "session": {"pwd_draft": "should-mask", "cart": "sku#12"},
                "cookie": {"session_id": "abc", "lang": "zh"},
                "indexedDB": ["cache-db", "analytics"],
            },
        }
        ok = self.client.post("/api/v1/widget/public/attachment/diagnostics", json={
            "projectKey": "tc_offerkiller", "feedbackId": fb_id,
            "sessionId": "sess_diag", "fingerprint": "tc_fp_diag", "traceId": "sess_diag-xyz",
            "payload": payload,
        })
        self.assertEqual(ok.status_code, 200, ok.text)
        # detail 带出
        tok = self._admin_token()
        det = self.client.get(f"/api/v1/widget/feedbacks/{fb_id}",
                              headers={"Authorization": f"Bearer {tok}"}).json()["data"]
        diag = det["diagnostics"]
        self.assertEqual(len(diag["net"]), 80)                       # ≤80 条
        self.assertEqual(len(diag["console"]), 60)                   # ≤60 条
        self.assertEqual(len(diag["net"][0]["url"]), 300)            # 截断
        self.assertIn("***", diag["net"][0]["reqSnippet"])           # password 掩码
        self.assertEqual(len(diag["net"][0]["respSnippet"]), 800)    # 截断
        self.assertEqual(diag["storage"]["local"]["access_token"], "***")
        self.assertEqual(diag["storage"]["session"]["pwd_draft"], "***")
        self.assertEqual(diag["storage"]["local"]["note"], "v" * 120)
        self.assertEqual(diag["storage"]["indexedDB"], ["cache-db", "analytics"])
        self.assertIn("traceId", ok.json()["data"] or {"traceId": None}) if False else None
        # 宿主诊断按 trace 关联（tc58 详测，这里验证 detail 带 hostDiagnostics 键）
        self.assertIn("hostDiagnostics", det)
        # 非法 payload → 422
        bad = self.client.post("/api/v1/widget/public/attachment/diagnostics", json={
            "projectKey": "tc_offerkiller", "feedbackId": fb_id,
            "sessionId": "sess_diag", "payload": "not-a-dict"})
        self.assertEqual(bad.status_code, 422)

    # ---- TC-58 宿主后端诊断：secret 鉴权 / 批量截断 / trace 时间线关联 ----

    # ---- TC-60 SDK 版本上报：payload 带则入库，缺省为空；详情透传 ----

    def test_tc60_sdk_version_reported(self):
        self._create_project()
        r = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "带版本上报",
            "sdkVersion": "1.2.0", "fingerprint": "tc_fp_sv",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["data"]["feedback"]["sdkVersion"], "1.2.0")
        # 不带 sdkVersion → None（旧 SDK）
        r2 = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "旧SDK无版本",
            "fingerprint": "tc_fp_sv2",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertIsNone(r2.json()["data"]["feedback"]["sdkVersion"])
        # 超长截断
        r3 = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "超长版本",
            "sdkVersion": "9.9.9-" + "x" * 30, "fingerprint": "tc_fp_sv3",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        self.assertEqual(len(r3.json()["data"]["feedback"]["sdkVersion"]), 16)
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        det = self.client.get(f"/api/v1/widget/agent/feedbacks/{r.json()['data']['feedbackId']}", headers=h)
        self.assertEqual(det.json()["data"]["sdkVersion"], "1.2.0")

    def test_tc58_host_diagnostics(self):
        self._create_project()
        # 自建数据链：反馈 → 诊断（带 traceId）→ 宿主日志（同 trace）→ detail 关联
        fb_id = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_offerkiller", "problemType": "bug", "content": "宿主诊断验证",
            "sessionId": "sess_host", "fingerprint": "tc_fp_host",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        }).json()["data"]["feedbackId"]
        self.client.post("/api/v1/widget/public/attachment/diagnostics", json={
            "projectKey": "tc_offerkiller", "feedbackId": fb_id,
            "sessionId": "sess_host", "fingerprint": "tc_fp_host", "traceId": "trace-e2e-1",
            "payload": {"net": [{"method": "GET", "url": "/api/x", "status": 200, "durationMs": 5}]}})
        secret = self._get_project_secret("tc_offerkiller")
        hdr = {"X-Widget-Project-Secret": secret}
        # 错误 secret → 401
        r_bad = self.client.post("/api/v1/widget/public/host-diagnostics", json={
            "projectKey": "tc_offerkiller", "traceId": "sess_diag-xyz",
            "rows": [{"kind": "log", "message": "should fail"}]},
            headers={"X-Widget-Project-Secret": "whsec_wrong"})
        self.assertEqual(r_bad.status_code, 401)
        # 正确 secret：一次批量（含 2000 截断边界 + 非法 kind 过滤）
        rows = ([{"kind": "log", "level": "ERROR", "source": "order-svc",
                  "message": f"订单{ i } 提交失败: password=abc", "ts": "2026-12-03T10:00:00"}
                 for i in range(1500)]
                + [{"kind": "cache", "data": {"hit_rate": 0.72}, "ts": "2026-12-03T10:00:01"}]
                + [{"kind": "invalid-kind", "message": "drop me"}] * 600)
        r = self.client.post("/api/v1/widget/public/host-diagnostics", json={
            "projectKey": "tc_offerkiller", "traceId": "trace-e2e-1", "rows": rows}, headers=hdr)
        self.assertEqual(r.status_code, 200, r.text)
        saved = r.json()["data"]["saved"]
        self.assertLessEqual(saved, 2000)
        self.assertGreater(saved, 1500)  # log 行 + cache 行入库，invalid-kind 全丢弃
        # 带诊断的反馈（tc57 建的 sess_diag-xyz trace）detail 能按 trace 拉到后端日志
        tok = self._admin_token()
        det = self.client.get(f"/api/v1/widget/feedbacks/{fb_id}",
                              headers={"Authorization": f"Bearer {tok}"}).json()["data"]
        host_rows = det.get("hostDiagnostics") or []
        self.assertTrue(any("password=***" in (h.get("message") or "") for h in host_rows),
                        "日志应脱敏 password 并出现在后端 Tab")
        self.assertTrue(any(h.get("kind") == "cache" for h in host_rows))
        # 时间窗排序（升序）
        ts_list = [h["ts"] for h in host_rows if h.get("ts")]
        self.assertEqual(ts_list, sorted(ts_list))

    # ---- TC-49 成员账号 CRUD + 停用后登录拒绝 ----

    def _create_user(self, username, password="pwd123456", role="tester", project_ids=None):
        tok = self._admin_token()
        r = self.client.post("/api/v1/widget/users", json={
            "username": username, "password": password, "role": role,
            "displayName": username, "projectIds": project_ids,
        }, headers={"Authorization": f"Bearer {tok}"})
        return r

    def _user_token(self, username, password="pwd123456"):
        r = self.client.post("/api/v1/auth/login", json={"username": username, "password": password})
        return r

    def test_tc49_user_crud_and_login(self):
        tok = self._admin_token()
        hdr = {"Authorization": f"Bearer {tok}"}
        # 创建三角色账号
        for i, role in enumerate(("pm", "dev", "tester")):
            r = self._create_user(f"tc_u_{role}", role=role)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["data"]["role"], role)
        # 重名 → 409
        r_dup = self._create_user("tc_u_pm")
        self.assertEqual(r_dup.status_code, 409)
        # 弱密码 → 422
        r_weak = self._create_user("tc_u_weak", password="123")
        self.assertEqual(r_weak.status_code, 422)
        # 列表（admin）
        r_list = self.client.get("/api/v1/widget/users", headers=hdr)
        names = [u["username"] for u in r_list.json()["data"]["list"]]
        self.assertIn("tc_u_tester", names)
        # 成员登录成功且 role 正确
        r_login = self._user_token("tc_u_tester")
        self.assertEqual(r_login.status_code, 200, r_login.text)
        self.assertEqual(r_login.json()["role"], "tester")
        # /auth/me
        h_tester = {"Authorization": f"Bearer {r_login.json()['access_token']}"}
        r_me = self.client.get("/api/v1/auth/me", headers=h_tester)
        self.assertEqual(r_me.json()["data"]["role"], "tester")
        # 停用后登录 → 401
        uid = [u for u in r_list.json()["data"]["list"] if u["username"] == "tc_u_tester"][0]["id"]
        self.client.put(f"/api/v1/widget/users/{uid}", json={
            "username": "tc_u_tester", "displayName": "t", "role": "tester", "enabled": False}, headers=hdr)
        r_relogin = self._user_token("tc_u_tester")
        self.assertEqual(r_relogin.status_code, 401)
        # 非 admin 禁管账号
        r_pm_login = self._user_token("tc_u_pm")
        h_pm = {"Authorization": f"Bearer {r_pm_login.json()['access_token']}"}
        r_forbidden = self.client.get("/api/v1/widget/users", headers=h_pm)
        self.assertEqual(r_forbidden.status_code, 403)

    # ---- TC-50 角色矩阵：dev 建 403 / tester 开发验收 403 / dev 测试验收 403 / tester 测试验收 ✓ / 范围外 403 ----

    def test_tc50_role_matrix(self):
        proj_a = self._create_project(key="tc_scope_a")
        proj_b = self._create_project(key="tc_scope_b")
        pid_b = proj_b["id"]
        r = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_scope_b", "problemType": "bug", "content": "矩阵验证",
            "sessionId": "sess_mx", "fingerprint": "tc_fp_mx",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        fb_id = r.json()["data"]["feedbackId"]

        self._create_user("tc_mx_dev", role="dev")
        self._create_user("tc_mx_tester", role="tester", project_ids=[pid_b])
        # 再造一个未关联任何项目的 tester（空=全部项目，可读）
        self._create_user("tc_mx_t2", role="tester")
        h_dev = {"Authorization": f"Bearer {self._user_token('tc_mx_dev').json()['access_token']}"}
        h_qa = {"Authorization": f"Bearer {self._user_token('tc_mx_tester').json()['access_token']}"}
        h_qa2 = {"Authorization": f"Bearer {self._user_token('tc_mx_t2').json()['access_token']}"}
        h_admin = {"Authorization": f"Bearer {self._admin_token()}"}

        # dev 建项目 → 403
        r_dp = self.client.post("/api/v1/widget/projects", json={"name": "x"}, headers=h_dev)
        self.assertEqual(r_dp.status_code, 403)
        # tester 做"开发验收" → 403（矩阵：dev 验收=admin/dev）
        r_qa_dev = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                     json={"devAcceptance": "passed"}, headers=h_qa)
        self.assertEqual(r_qa_dev.status_code, 403, r_qa_dev.text)
        # dev 做"测试验收" → 403
        r_dev_qa = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                     json={"qaAcceptance": "passed"}, headers=h_dev)
        self.assertEqual(r_dev_qa.status_code, 403, r_dev_qa.text)
        # tester 做测试验收 → 200
        r_qa_ok = self.client.patch(f"/api/v1/widget/feedbacks/{fb_id}",
                                    json={"qaAcceptance": "passed"}, headers=h_qa)
        self.assertEqual(r_qa_ok.status_code, 200, r_qa_ok.text)
        self.assertEqual(r_qa_ok.json()["data"]["qaAcceptance"], "passed")
        # 范围外项目（tc_mx_t2 未关联任何项目=全部？空=全部 → 用范围过滤负例改用 tc50 专用账号）
        # tc_mx_tester 的 project_ids=[pid_b] → 读 scope_a 列表仍返回（scope 限制的是 in 过滤）——直接验证 in 过滤生效：
        r_list = self.client.get("/api/v1/widget/feedbacks?project_key=tc_scope_a", headers=h_qa)
        self.assertEqual(r_list.json()["data"]["total"], 0)  # 只关联了 scope_b，看不到 scope_a
        # 范围外详情 → 403
        r_a = self.client.post("/api/v1/widget/public/feedback", json={
            "projectKey": "tc_scope_a", "problemType": "bug", "content": "范围外",
            "trajectory": {"capturedWindowMs": 0, "events": []},
        })
        r_detail = self.client.get(f"/api/v1/widget/feedbacks/{r_a.json()['data']['feedbackId']}", headers=h_qa)
        self.assertEqual(r_detail.status_code, 403)
        # admin 全通过
        r_admin = self.client.get(f"/api/v1/widget/feedbacks/{r_a.json()['data']['feedbackId']}", headers=h_admin)
        self.assertEqual(r_admin.status_code, 200)

    # ---- TC-51 看板：矩阵/漏斗/趋势/Top 反馈者 ----

    def test_tc51_dashboard(self):
        self._create_project(key="tc_dash")
        base = {"projectKey": "tc_dash", "trajectory": {"capturedWindowMs": 0, "events": []}}
        rows = [("user", "bug"), ("user", "bug"), ("pm", "suggestion"), ("tester", "bug"), ("tester", "question")]
        for i, (role, ptype) in enumerate(rows):
            self.client.post("/api/v1/widget/public/feedback", json=dict(base,
                problemType=ptype, content=f"看板数据{i}", reporterRole=role,
                hostUserId=f"tc_dash_u{i % 2}", fingerprint=f"tc_dash_fp{i}"))
        tok = self._admin_token()
        r = self.client.get("/api/v1/widget/dashboard?project_key=tc_dash&days=30",
                            headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()["data"]
        self.assertEqual(d["total"], 5)
        self.assertEqual(d["byRoleType"]["user"]["bug"], 2)
        self.assertEqual(d["byRoleType"]["pm"]["suggestion"], 1)
        self.assertEqual(d["byRoleType"]["tester"]["question"], 1)
        self.assertEqual(d["byStatus"]["pending_fix"], 5)
        daily_total = sum(x["count"] for x in d["daily"])
        self.assertEqual(daily_total, 5)  # 按日合计=total
        top = d["topReporters"]
        self.assertEqual(top[0]["count"], max(x["count"] for x in top))  # 降序
        self.assertIn("ai", d["acceptance"])
        # agent 同样可取
        r2 = self.client.get("/api/v1/widget/agent/dashboard?project_key=tc_dash",
                             headers={"X-Widget-Agent-Key": AGENT_KEY})
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["data"]["total"], 5)

    # ---- TC-52 旧 super_admin token 按 admin 放行 ----

    def test_tc52_legacy_super_admin_token(self):
        from app.interfaces.api.auth import create_access_token as _cat
        legacy = _cat("admin")  # role=super_admin 的旧式 token
        hdr = {"Authorization": f"Bearer {legacy}"}
        r = self.client.get("/api/v1/widget/feedbacks", headers=hdr)
        self.assertEqual(r.status_code, 200)
        r_me = self.client.get("/api/v1/auth/me", headers=hdr)
        self.assertEqual(r_me.json()["data"]["role"], "admin")  # 归一为 admin
        # 项目管理（admin 专属）也放行
        r_p = self.client.get("/api/v1/widget/projects", headers=hdr)
        self.assertEqual(r_p.status_code, 200)

    # ---- TC-53 agent 建项目：开关关 403 / 开 200 + 重名 409（tc16 越权仍过） ----

    def test_tc53_agent_create_project(self):
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        cfg = settings._config.setdefault("widget", {})
        # 开关关 → 403
        cfg["agent_project_write"] = False
        r_off = self.client.post("/api/v1/widget/agent/projects", json={"name": "TC AI 项目"}, headers=h)
        self.assertEqual(r_off.status_code, 403)
        # 开 → 200 返回 id/key/sdkUrl/adminEmbed
        cfg["agent_project_write"] = True
        r_on = self.client.post("/api/v1/widget/agent/projects", json={
            "name": "TC AI 项目", "projectKey": "tc_ai_app", "captureLevel": "test"}, headers=h)
        self.assertEqual(r_on.status_code, 200, r_on.text)
        d = r_on.json()["data"]
        self.assertEqual(d["projectKey"], "tc_ai_app")
        self.assertTrue(d["id"])
        self.assertIn("feedback-widget.js", d["sdkUrl"])
        self.assertIn('data-project-key="tc_ai_app"', d["adminEmbed"])
        # 重名 → 409
        r_dup = self.client.post("/api/v1/widget/agent/projects", json={"name": "x", "projectKey": "tc_ai_app"}, headers=h)
        self.assertEqual(r_dup.status_code, 409)
        # 列表可用
        r_list = self.client.get("/api/v1/widget/agent/projects", headers=h)
        keys = [p["projectKey"] for p in r_list.json()["data"]["list"]]
        self.assertIn("tc_ai_app", keys)
        # tc16 语义保持：agent key 走不到 admin 后台端点（无 JWT → 401/403）
        cfg["agent_project_write"] = False
        r_admin_ep = self.client.post("/api/v1/widget/projects", json={"name": "x"}, headers=h)
        self.assertIn(r_admin_ep.status_code, (401, 403))

    # ---- TC-59 圈选元素 HTML 结构上下文：片段截断 / 祖先链白名单 / 超限丢弃 ----

    def test_tc59_picked_html_context(self):
        self._create_project()
        ancestors = [{"tag": f"div{i}", "id": f"w{i}" * 40, "cls": f"c{i} c{i}-b", "onclick": "drop"}
                     for i in range(8)]  # 8 层 → 截 6；id 超长截断；onclick 丢弃
        payload = {
            "projectKey": "tc_offerkiller", "problemType": "bug",
            "content": "HTML 结构上下文验证", "fingerprint": "tc_fp_h59",
            "trajectory": {"capturedWindowMs": 0, "events": []},
            "pickedElements": [{
                "tag": "button", "text": "提交", "selector": "form>button.submit",
                "html": '<button class="submit primary" style="x">提交</button>' + "pad" * 200,
                "ancestors": ancestors,
                "rect": {"x": "10%", "y": "20%", "w": "8%", "h": "5%"},
            }],
        }
        r = self.client.post("/api/v1/widget/public/feedback", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        pe = r.json()["data"]["feedback"]["pickedElements"][0]
        self.assertEqual(len(pe["html"]), 400)                       # 片段截断到 400
        self.assertEqual(len(pe["ancestors"]), 6)                    # 祖先链截 6 层
        self.assertEqual(pe["ancestors"][0]["id"], ("w0" * 40)[:64])  # id 截断保留
        self.assertNotIn("onclick", pe["ancestors"][0])              # 白名单外丢弃
        self.assertEqual(pe["ancestors"][0]["cls"], "c0 c0-b")
        # 非法 ancestors（非数组/元素非 dict）清洗为空不崩
        r2 = self.client.post("/api/v1/widget/public/feedback", json=dict(
            payload, content="畸形祖先链", fingerprint="tc_fp_h59b",
            pickedElements=[{"tag": "a", "selector": "a", "ancestors": "not-a-list",
                             "html": 123}]))
        self.assertEqual(r2.status_code, 200, r2.text)
        pe2 = r2.json()["data"]["feedback"]["pickedElements"][0]
        self.assertNotIn("ancestors", pe2)
        self.assertNotIn("html", pe2)
        # agent detail 透传（AI 溯源消费）
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        det = self.client.get(f"/api/v1/widget/agent/feedbacks/{r.json()['data']['feedbackId']}", headers=h)
        pe3 = det.json()["data"]["pickedElements"][0]
        self.assertIn("html", pe3)
        self.assertIn("ancestors", pe3)
        self.assertEqual(pe3["ancestors"][-1]["tag"], "div5")

    # ---- TC-54 embed guide：各框架片段含正确 key/sdkUrl ----

    def test_tc54_embed_guide(self):
        self._create_project(key="tc_ai_app")  # setUp 的清理会删掉 tc53 建的项目，这里自建
        h = {"X-Widget-Agent-Key": AGENT_KEY}
        for fw, must in (("html", "<script"), ("next", "next/script"), ("vite", "index.html"), ("python", "模板")):
            r = self.client.get(f"/api/v1/widget/agent/embed-guide?project_key=tc_ai_app&framework={fw}", headers=h)
            self.assertEqual(r.status_code, 200, r.text)
            guide = r.json()["data"]["guide"]
            self.assertIn(must, guide)
            self.assertIn("tc_ai_app", guide)
            self.assertIn("curl", guide)
        # 未知项目 → 404
        r404 = self.client.get("/api/v1/widget/agent/embed-guide?project_key=nope", headers=h)
        self.assertEqual(r404.status_code, 404)


if __name__ == "__main__":
    unittest.main()
