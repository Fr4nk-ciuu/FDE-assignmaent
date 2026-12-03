"""错误码枚举与业务异常（技术方案 3.5 错误码表）。"""

from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    """错误码表。每个码绑定固定 HTTP 状态与默认文案，禁止临时拼字符串。"""

    OK = "OK"
    INVALID_INPUT = "INVALID_INPUT"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN_SCOPE = "FORBIDDEN_SCOPE"
    NEED_CONFIRM = "NEED_CONFIRM"
    DATA_STALE = "DATA_STALE"
    RULE_VERSION_CONFLICT = "RULE_VERSION_CONFLICT"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    @property
    def http(self) -> int:
        return _HTTP[self]

    @property
    def default_msg(self) -> str:
        return _MSG[self]


# DATA_STALE / MODEL_UNAVAILABLE 用 200 返回：结论仍然正确，只是附带降级标记
_HTTP = {
    ErrorCode.OK: 200,
    ErrorCode.INVALID_INPUT: 400,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN_SCOPE: 403,
    ErrorCode.NEED_CONFIRM: 409,
    ErrorCode.DATA_STALE: 200,
    ErrorCode.RULE_VERSION_CONFLICT: 409,
    ErrorCode.MODEL_UNAVAILABLE: 200,
    ErrorCode.UPSTREAM_TIMEOUT: 504,
    ErrorCode.INTERNAL_ERROR: 500,
}

_MSG = {
    ErrorCode.OK: "成功",
    ErrorCode.INVALID_INPUT: "参数缺失或格式错误",
    ErrorCode.UNAUTHENTICATED: "未登录或会话已失效",
    ErrorCode.FORBIDDEN_SCOPE: "无权访问该数据",
    ErrorCode.NEED_CONFIRM: "须人工确认，已建交接单",
    ErrorCode.DATA_STALE: "数据超 15 分钟未刷新",
    ErrorCode.RULE_VERSION_CONFLICT: "存在两版并存的规则",
    ErrorCode.MODEL_UNAVAILABLE: "模型不可用，已降级为规则模板",
    ErrorCode.UPSTREAM_TIMEOUT: "上游系统超时",
    ErrorCode.INTERNAL_ERROR: "服务内部错误",
}


class AppError(Exception):
    """业务异常基类：被全局处理器转成对应 HTTP 状态 + 失败信封。"""

    def __init__(self, code: ErrorCode, msg: str | None = None) -> None:
        self.code = code
        self.msg = msg or code.default_msg
        super().__init__(self.msg)


class InvalidInput(AppError):
    def __init__(self, msg: str) -> None:
        super().__init__(ErrorCode.INVALID_INPUT, msg)


class Unauthenticated(AppError):
    def __init__(self, msg: str | None = None) -> None:
        super().__init__(ErrorCode.UNAUTHENTICATED, msg)


class ForbiddenScope(AppError):
    def __init__(self, msg: str = "无权访问该数据") -> None:
        super().__init__(ErrorCode.FORBIDDEN_SCOPE, msg)


class ModelUnavailable(AppError):
    """本地模型不可用、超时或输出不可信；上层应降级为规则模板。"""

    def __init__(self, msg: str = "模型不可用，已降级") -> None:
        super().__init__(ErrorCode.MODEL_UNAVAILABLE, msg)
