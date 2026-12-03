"""统一响应信封（技术方案 3.5 / 10.2）。

所有接口——包括异常路径——都只返回这一种结构：
    {"ok": true,  "data": {...}, "error": null}
    {"ok": false, "data": null,  "error": {"code": "...", "msg": "..."}}
"""

from __future__ import annotations

# 定义统一信封的类型别名，约束 data 为任意可序列化对象、error 为可选字典
Envelope = dict[str, object]


def ok(data: object = None) -> Envelope:
    """构造成功响应。

    入参:
        data: 业务数据，必须可被 JSON 序列化；不需要返回数据时传 None。
    出参:
        形如 {"ok": True, "data": ..., "error": None} 的字典。
    失败行为:
        本函数不做异常捕获；若 data 不可序列化，由上层 FastAPI 序列化阶段
        抛 TypeError，统一异常处理器会转为 INTERNAL_ERROR 信封。
    """
    # 成功时 error 恒为 None，保证前端只需判断 ok 一个字段
    return {"ok": True, "data": data, "error": None}


def fail(code: str, msg: str) -> Envelope:
    """构造失败响应。

    入参:
        code: 机器可读的错误码，取自 errors.ErrorCode 枚举，禁止临时拼字符串。
        msg:  面向用户的中文提示，不得包含学号、姓名等个人信息。
    出参:
        形如 {"ok": False, "data": None, "error": {"code":..., "msg":...}} 的字典。
    失败行为:
        不抛异常；即使 code 不在枚举内也照常返回，由审计日志记录非法码。
    """
    # 失败时 data 恒为 None，前端拿到 ok=false 即可直接读 error.msg 展示
    return {"ok": False, "data": None, "error": {"code": code, "msg": msg}}
