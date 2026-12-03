"""FastAPI 实例装配：中间件、异常兜底、路由、健康检查。

启动：
    uvicorn app.main:app --host 127.0.0.1 --port 8000
Ollama 不在也能跑：预检自动降级为规则模板，/health 里 llm=false。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.kg_store import KgStore
from app.adapters.ollama_client import OllamaClient
from app.api import graph as api_graph
from app.api import handoff as api_handoff
from app.api import metrics as api_metrics
from app.api import precheck as api_precheck
from app.api import students as api_students
from app.api.deps import respond
from app.common.envelope import fail, ok
from app.common.errors import AppError, ErrorCode
from app.config import Settings, load_settings
from app.domain.graph.query import GraphQuery

log = logging.getLogger("precheck")


def create_app(settings_path: str | None = None) -> FastAPI:
    settings: Settings = load_settings(settings_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = KgStore(settings.kg.db_path)
        app.state.settings = settings
        app.state.store = store
        app.state.graph = GraphQuery(store, settings.kg.stale_minutes)
        client = OllamaClient(
            settings.llm.base_url, settings.llm.model, settings.llm.temperature,
            settings.llm.max_tokens, settings.llm.timeout_s,
        )
        # 探活失败不算启动失败：整个系统在无模型时仍 100% 返回规则结论（验收标准"模型不可用"）
        app.state.llm = client if client.ping() else None
        log.warning("Ollama %s", "可用" if app.state.llm else "不可用，预检将降级为规则模板")
        yield

    app = FastAPI(title="排课选课冲突前置校验系统", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError):
        return respond(fail(exc.code.value, exc.msg), exc.code.http)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", [])[1:]) or "body"
        return respond(fail(ErrorCode.INVALID_INPUT.value, f"参数 {loc} 缺失或格式错误"), 400)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("未处理异常: %s", exc)
        return respond(fail(ErrorCode.INTERNAL_ERROR.value, ErrorCode.INTERNAL_ERROR.default_msg), 500)

    @app.get("/health")
    def health(request: Request):
        graph: GraphQuery = request.app.state.graph
        snap = graph.snapshot_state()
        return respond(ok({
            "kg": snap["data_version"] is not None,
            "llm": request.app.state.llm is not None,
            "snapshot": snap,
            "model": settings.llm.model,
        }))

    app.include_router(api_precheck.router, prefix="/api/v1")
    app.include_router(api_graph.router, prefix="/api/v1")
    app.include_router(api_handoff.router, prefix="/api/v1")
    app.include_router(api_metrics.router, prefix="/api/v1")
    app.include_router(api_students.router, prefix="/api/v1")
    app.mount("/", StaticFiles(directory=str(__import__("pathlib").Path(__file__).parent / "static"), html=True), name="static")
    return app


def __getattr__(name: str):
    # 懒装配：`uvicorn app.main:app` 时才读配置；测试里 import 本模块不会因缺盐而报错
    if name == "app":
        app = create_app()
        globals()["app"] = app
        return app
    raise AttributeError(name)
