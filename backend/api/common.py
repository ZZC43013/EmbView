"""
API 统一响应格式（阶段 A）

所有 JSON 端点统一返回 {code, data, message}：
- code = 0 表示成功；非 0 与 HTTP 状态码语义一致
- data 为业务数据（成功时），失败时为 null
- message 为可读信息

SSE 流式端点（/api/chat）与文件流端点（FileResponse）不适用该包装。
"""
from typing import Any, Optional


def ok(data: Any = None, message: str = "ok") -> dict:
    """成功响应"""
    return {"code": 0, "data": data, "message": message}


def fail(code: int, message: str, data: Any = None) -> dict:
    """失败响应（code 与 HTTP 状态码语义一致）"""
    return {"code": code, "data": data, "message": message}


def unpack_payload(payload: dict) -> Any:
    """取出统一响应中的业务数据（供服务端复用端点逻辑时使用）"""
    if isinstance(payload, dict) and "code" in payload:
        return payload.get("data")
    return payload
