"""配置加载（独立项目版）—— 环境变量优先，支持运行时覆盖（测试用）。

用法与主项目同签名：settings.get("widget.hot_threshold", 5)
环境变量映射：widget.hot_threshold -> WIDGET_HOT_THRESHOLD（点路径转下划线大写）
运行时覆盖：settings._config["widget"]["hot_threshold"] = 5（测试直接写嵌套 dict）
"""

import os


class Settings:
    _instance = None
    _config: dict = {}  # 运行时覆盖层（测试/调试用），结构 {"widget": {"key": value}}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._config = {}
        return cls._instance

    def get(self, path: str, default=None):
        # 1) 运行时覆盖（测试注入）
        parts = path.split(".")
        node = self._config
        for p in parts:
            if isinstance(node, dict) and p in node:
                node = node[p]
            else:
                node = None
                break
        if node is not None:
            return node
        # 2) 环境变量（widget.hot_threshold -> WIDGET_HOT_THRESHOLD）
        env_key = "_".join(parts).upper()
        env_val = os.environ.get(env_key)
        if env_val is not None:
            return _coerce(env_val)
        # 3) 默认值
        return default


def _coerce(v: str):
    """环境变量字符串 -> bool/int/float/list（宽松推断）"""
    low = v.strip().lower()
    if low in ("true", "yes", "on", "1"):
        return True
    if low in ("false", "no", "off", "0"):
        return False
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    if v.startswith("[") and v.endswith("]"):
        try:
            import json
            return json.loads(v)
        except Exception:
            return v
    return v


settings = Settings()
