"""
示例宿主后端——演示 install_feedback_trace 三行接入与端到端效果。

跑法（HappyFeedback 服务已起在 :8700 时）：
    cd integrations/fastapi
    WIDGET_PROJECT_KEY=demo WIDGET_PROJECT_SECRET=<后台项目管理里的验签密钥> \
    uvicorn example_app:app --port 8901
然后带 trace 头打一次接口，到后台详情「🖥 后端」Tab 看日志：
    curl -H "X-FB-Trace: sess_xxx-1" http://localhost:8901/api/orders/1
"""

import logging
import os

from fastapi import FastAPI

from happyfeedback_trace import install_feedback_trace

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

app = FastAPI(title="宿主示例后端")


@app.get("/api/orders/{order_id}")
async def get_order(order_id: int):
    logging.getLogger("order-svc").info("查订单 %s：命中缓存 order:%s", order_id, order_id)
    return {"orderId": order_id, "status": "paid"}


@app.get("/api/broken")
async def broken():
    logging.getLogger("order-svc").error("下单失败: password=secret123 校验不过")
    return {"ok": False}


if __name__ == "__main__" or True:  # import 即安装（示例从简；生产放在创建 app 后）
    hook = install_feedback_trace(
        app,
        base_url=os.environ.get("FEEDBACK_BASE_URL", "http://localhost:8700"),
        project_key=os.environ.get("WIDGET_PROJECT_KEY", "demo"),
        project_secret=os.environ.get("WIDGET_PROJECT_SECRET", ""),
        service_name="demo-host-backend",
    )
