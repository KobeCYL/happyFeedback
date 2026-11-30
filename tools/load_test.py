"""反馈插件负载测试 —— 并发限流正确性 + 并发账本一致性 + 延迟分布。

两轮设计：
  Round A（限流轮）：IP 限流 20/天 生效时，40 并发提交 -> 预期 20 个 200 + 20 个 429。
                    若出现 21+ 个 200，说明限流计数存在并发竞态（非锁定 count）。
  Round B（吞吐轮）：临时调大 ip 限流后，200 并发同用户提交 -> 验证 GET_LOCK 串行化下
                    balance_after 严格 1..N 无重复，并统计延迟分位。

用法：
    python load_test.py --round a            # 限流轮（40 并发）
    python load_test.py --round b            # 吞吐轮（200 并发，需先调大限流）
    python load_test.py --cleanup            # 清理 loadtest 项目数据
"""

import argparse
import json
import secrets
import statistics
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

BASE = "http://localhost:8007/api/v1"
ADMIN = {"username": "admin", "password": "admin123"}
PROJECT_KEY = "loadtest"


def req(path, method="GET", body=None, headers=None, timeout=30):
    r = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read())


def submit_once(i, user_id):
    payload = {
        "projectKey": PROJECT_KEY,
        "problemType": "bug",
        "content": f"负载测试第{i}条",
        "hostUserId": user_id,
        "fingerprint": f"load_fp_{secrets.token_hex(8)}",
        "pageUrl": "http://localhost:8007/load",
        "trajectory": {"capturedWindowMs": 0, "events": []},
    }
    t0 = time.perf_counter()
    try:
        r = urllib.request.Request(BASE + "/widget/public/feedback",
                                   data=json.dumps(payload).encode(),
                                   headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=30) as resp:
            data = json.loads(resp.read())
            ms = (time.perf_counter() - t0) * 1000
            return resp.status, ms, data.get("data", {}).get("rewardPoints", 0)
    except urllib.error.HTTPError as e:
        ms = (time.perf_counter() - t0) * 1000
        return e.code, ms, None
    except Exception as e:
        return -1, ms, str(e)


def ensure_project(points=1):
    tok = req("/auth/login", "POST", ADMIN)["access_token"]
    H = {"Authorization": "Bearer " + tok}
    existing = [p for p in req("/widget/projects", headers=H)["data"]["list"]
                if p["projectKey"] == PROJECT_KEY]
    body = {
        "name": "负载测试专用", "projectKey": PROJECT_KEY,
        "allowedOrigins": [], "rewardPointsPerFeedback": points,
        "rewardRequiresUser": True, "enabled": True,
    }
    if existing:
        body["projectKey"] = PROJECT_KEY
        req("/widget/projects/" + existing[0]["id"], "PUT", body, H)
        print(f"项目复用（重置为 {points} 分）")
    else:
        req("/widget/projects", "POST", body, H)
        print(f"项目已创建（{points} 分）")


def run_round(workers, total, user_id):
    print(f"\n>>> {total} 并发请求 × {workers} 线程（用户 {user_id}）")
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda i: submit_once(i, user_id), range(total)))
    wall = time.perf_counter() - t0

    ok = [r for r in results if r[0] == 200]
    limited = [r for r in results if r[0] == 429]
    errors = [r for r in results if r[0] not in (200, 429)]
    lat = sorted(r[1] for r in ok) or [0]

    def pct(p):
        idx = min(len(lat) - 1, int(len(lat) * p / 100))
        return lat[idx]

    print(f"成功 200: {len(ok)}  | 限流 429: {len(limited)}  | 其他错误: {len(errors)}")
    if errors:
        print(f"  错误样例: {errors[:3]}")
    print(f"总耗时 {wall:.2f}s | 吞吐 {total / wall:.1f} req/s")
    if ok:
        print(f"成功请求延迟: p50={pct(50):.0f}ms  p90={pct(90):.0f}ms  p95={pct(95):.0f}ms  max={lat[-1]:.0f}ms")
    return ok, limited, errors


def verify_ledger(user_id):
    """核对账本：笔数、总额、balance_after 集合严格 1..N（每笔 points=1 场景）"""
    import subprocess
    q = (f"SELECT COUNT(*), SUM(points), COUNT(DISTINCT balance_after), "
         f"MIN(balance_after), MAX(balance_after) FROM widget_point_ledger "
         f"WHERE host_user_id='{user_id}';")
    out = subprocess.run(
        ["docker", "exec", "xiaozhi-esp32-server-db", "mysql", "-uroot", "-p123456",
         "feedback_db", "-N", "-e", q],
        capture_output=True, text=True)
    line = out.stdout.strip().splitlines()[0] if out.stdout.strip() else "0\tNULL\t0\tNULL\tNULL"
    cnt, total, distinct_ba, min_ba, max_ba = line.split("\t")
    cnt, total, distinct_ba = int(cnt), int(float(total)), int(distinct_ba)
    min_ba, max_ba = int(float(min_ba)), int(float(max_ba))
    ok = (cnt == total == distinct_ba and min_ba == 1 and max_ba == cnt)
    print(f"\n账本核对: {cnt} 笔 | 总额 {total} | balance_after 去重 {distinct_ba} | 范围 {min_ba}..{max_ba}")
    print("✅ balance_after 严格 1..N 无重复无遗漏（GET_LOCK 串行化生效）" if ok
          else "❌ 账本不一致（并发竞态）")


def cleanup():
    tok = req("/auth/login", "POST", ADMIN)["access_token"]
    H = {"Authorization": "Bearer " + tok}
    projects = [p for p in req("/widget/projects", headers=H)["data"]["list"]
                if p["projectKey"] == PROJECT_KEY]
    if projects:
        body = {"name": "负载测试专用", "projectKey": PROJECT_KEY, "enabled": False,
                "rewardPointsPerFeedback": 0, "rewardRequiresUser": True}
        req("/widget/projects/" + projects[0]["id"], "PUT", body, H)
        print("loadtest 项目已停用（数据保留待查，如需删数据直接删该项目行即可级联清理）")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--round", choices=["a", "b"], default=None)
    p.add_argument("--cleanup", action="store_true")
    args = p.parse_args()
    if not args.cleanup and not args.round:
        p.error("需要 --round a|b 或 --cleanup")

    if args.cleanup:
        cleanup()
        return

    ensure_project(points=1)
    if args.round == "a":
        # 限流轮：ip 限流 20/天 生效
        ok, limited, errors = run_round(workers=20, total=40, user_id="u_load_a")
        print(f"\n限流判定: 预期 20 成功 / 20 限流；实际 {len(ok)} 成功 / {len(limited)} 限流", end="  ")
        if len(ok) == 20:
            print("✅ 限流精确")
        elif len(ok) > 20:
            print(f"⚠️ 并发竞态超额 {len(ok) - 20} 条（非锁定 count 计数）")
        else:
            print("⚠️ 比预期严格（当日 IP 额度已被占用）")
    else:
        # 吞吐轮：需先把 config.yaml ip_rate_limit_per_day 临时调大并重启容器
        ok, limited, errors = run_round(workers=50, total=200, user_id="u_load_b")
        if len(errors):
            print("⚠️ 存在异常请求，账本核对可能失败")
        verify_ledger("u_load_b")


if __name__ == "__main__":
    main()
