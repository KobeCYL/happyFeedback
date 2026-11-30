"""通用工具（独立项目自包含版）"""

import uuid


def generate_id() -> str:
    """32位无连字符 UUID（与主项目同格式）"""
    return uuid.uuid4().hex
