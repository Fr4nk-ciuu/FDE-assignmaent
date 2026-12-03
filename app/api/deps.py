"""鉴权依赖：会话 -> 角色，全部从服务端取，绝不接受请求体里的 role（技术方案 5.4）。"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from app.common.envelope import Envelope
from app.common.errors import Unauthenticated
from app.config import Session


def authenticate(request: Request) -> Session:
    auth = request.headers.get("Authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    session = request.app.state.settings.sessions.get(token)
    if session is None:
        raise Unauthenticated("未登录或会话已失效")
    return session


def services(request: Request) -> dict:
    """把 store / graph / llm / 配置打包，供端点传给 service 层。"""
    return {
        "store": request.app.state.store,
        "graph": request.app.state.graph,
        "llm": request.app.state.llm,
        "settings": request.app.state.settings,
    }


def respond(envelope: Envelope, status: int = 200) -> JSONResponse:
    """所有接口统一走这里输出信封，避免某个端点漏包。"""
    return JSONResponse(status_code=status, content=envelope, media_type="application/json; charset=utf-8")
