"""反馈插件奖励回调 mock receiver —— 验证 HMAC 验签与幂等入账。

用法：
    python mock_reward_receiver.py --port 9999 --secret whsec_xxx

把 http://127.0.0.1:9999/rewards/callback 填到后台项目管理的「收奖回调地址」，
secret 与项目配置一致。收到回调后打印验签结果与入账动作。
"""

import argparse
import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = None


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8")
        ts = self.headers.get("X-Widget-Timestamp", "")
        sig = self.headers.get("X-Widget-Signature", "")

        expect = "sha256=" + hmac.new(
            ARGS.secret.encode(), f"{ts}.{raw}".encode(), hashlib.sha256
        ).hexdigest()
        ok = hmac.compare_digest(expect, sig)
        payload = json.loads(raw)

        print("=" * 60)
        print(f"收到回调 -> {self.path}")
        print(f"验签: {'✅ 通过' if ok else '❌ 失败 (expect=' + expect[:20] + '... got=' + sig[:20] + '...)'}")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if ok:
            user = payload.get("user") or {}
            # 幂等入账：真实系统按 payload["eventId"] 去重
            print(f"➡️  给用户 {user.get('hostUserId')} 加 {payload.get('points')} 积分"
                  f"（幂等键 {payload.get('eventId')}）")
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def main():
    global ARGS
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=9999)
    p.add_argument("--secret", default="whsec_dev")
    p.add_argument("--host", default="0.0.0.0", help="默认绑 0.0.0.0（容器经网桥访问宿主机时必须）")
    ARGS = p.parse_args()
    server = ThreadingHTTPServer((ARGS.host, ARGS.port), Handler)
    print(f"mock reward receiver: http://{ARGS.host}:{ARGS.port}/rewards/callback (secret={ARGS.secret})")
    server.serve_forever()


if __name__ == "__main__":
    main()
