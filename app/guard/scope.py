"""数据范围校验：谁能看谁的数据（技术方案 5.4 / 10.3）。"""

from __future__ import annotations

import hmac

from app.adapters.kg_store import KgStore
from app.common.errors import ForbiddenScope
from app.config import Session
from app.guard.rbac import Role


def assert_scope(store: KgStore, ctx: Session, student_ref: str) -> None:
    """校验请求者是否有权访问该 student_ref 的数据。

    入参:
        ctx:         会话，含服务端解析出的角色 / 本人 ref / 所带班级。
        student_ref: 目标学生的盐化哈希，来自请求参数（不可信）。
    失败行为:
        越权时抛 ForbiddenScope，被全局处理器转为 403 + FORBIDDEN_SCOPE；
        不返回空数据、不返回默认值，避免"看起来成功"的静默越权。
    """
    # 角色只从服务端会话取：请求体里的 role 字段一律忽略
    try:
        role = Role(ctx.role)
    except ValueError:
        role = None  # 未知角色走下面的白名单拒绝
    if role is Role.STUDENT:
        # 学生只能看自己：哈希后严格等值比较，不能用包含/前缀匹配
        if ctx.own_student_ref is None or not hmac.compare_digest(student_ref, ctx.own_student_ref):
            _deny(store, ctx, student_ref, "只能查询本人选课")
    elif role is Role.COUNSELOR:
        # 辅导员只能看本班：班级边界来自服务端会话，不接受请求传入
        profile = store.student_profile(student_ref)
        if not profile or profile["class_id"] not in ctx.class_ids:
            _deny(store, ctx, student_ref, "只能查询本班学生")
    elif role in (Role.SCHEDULER, Role.ENGINEER, Role.DIRECTOR, Role.QUALITY):
        return
    else:
        _deny(store, ctx, student_ref, "角色未授权")


def _deny(store: KgStore, ctx: Session, student_ref: str, msg: str) -> None:
    # 留痕：每次拒绝写审计日志（谁、什么资源、什么动作、何时）；资源只记哈希前 8 位
    store.audit(ctx.name, ctx.role, f"student:{student_ref[:8]}", "scope", f"DENY {msg}")
    raise ForbiddenScope(msg)
