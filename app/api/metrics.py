"""指标取数：试点期只提供可核对的运营计数，不把笔数冒充验收比率。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import authenticate, respond, services
from app.common.envelope import ok
from app.config import Session
from app.guard import rbac

router = APIRouter()


@router.get("/metrics")
def metrics(request: Request, ctx: Session = Depends(authenticate)):
    svc = services(request)
    rbac.assert_role(svc["store"], ctx, "metrics", "read")
    c = svc["store"].event_counts()
    return respond(ok({
        "m1": {
            "name": "冲突前置发现率（分子计数）",
            "intercepted_with_alternative": c.get("intercept", 0),
            "note": "仅记录被拦截且给出可执行替代的笔数；分母须由顾明岚与傅景双签口径后才能计算比率（技术方案 Q1）",
        },
        "m5": {
            "name": "场地类转人工事件数（运营计数）",
            "manual_room_checks": c.get("manual_room", 0),
            "note": "这是事件笔数，不是技术方案定义的『人工判定错误建议数 ÷ 建议总数』；该比率仍需复核记录才能计算",
        },
        "handoffs_created": c.get("handoff", 0),
        "prechecks_total": c.get("precheck", 0),
        "note": "以上均为事件计数；验收指标 M2/M5 的比率口径尚未实现，不得直接当作验收结论",
    }))
