# 宿主后端钩子（FastAPI）

把宿主系统的接口行为、应用日志、缓存快照按 `X-FB-Trace` 关联到反馈详情「🖥 后端」Tab。

## 接入（三行）

```python
from integrations.fastapi.happyfeedback_trace import install_feedback_trace

hook = install_feedback_trace(app,
    base_url="https://t.widget.new123.vip:8443",   # HappyFeedback 地址
    project_key="offerkiller",                      # 你的 projectKey
    project_secret="whsec_...",                     # 后台「项目管理」里的验签密钥
    service_name="offerkiller-backend",             # 日志来源标识（可选）
    cache_snapshot=lambda trace: {...},             # 可选：缓存快照 callable
)
```

SDK 侧自动为同源请求带 `X-FB-Trace` 头（仅测试级采集开启时）；钩子只处理带该头的请求，其余零开销旁路。

## 四个测试系统入口（均已核实为 FastAPI）

| 系统 | 后端入口 | 建议安装位置 |
|---|---|---|
| offerkiller | `backend/app/main.py` | `create_app()` 内、`include_router` 之后 |
| meet_livekit | `server/main.py` | app 创建后 |
| resumeAIFilter | `backend/app/main.py` | 同上 |
| offerforge-jobs | `backend/app/main.py` | 同上 |

把本目录 `happyfeedback_trace.py` 拷入各后端（如 `backend/app/integrations/`），按上面三行安装即可。
只改工作区文件验证，勿直接提交对方仓库。

## 本地验证

```bash
cd integrations/fastapi
WIDGET_PROJECT_KEY=demo WIDGET_PROJECT_SECRET=<验签密钥> uvicorn example_app:app --port 8901 &
curl -H "X-FB-Trace: sess_test-1" http://localhost:8901/api/orders/1
# 反馈详情（该会话提交的反馈）「🖥 后端」Tab 出现 GET /api/orders/1 -> 200 日志
```
