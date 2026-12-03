"""角色—资源—动作权限矩阵（技术方案 5.1）。

查表为白名单：未命中即 403，不返回空数据、不返回默认值。
"""

from __future__ import annotations

from enum import Enum

from app.adapters.kg_store import KgStore
from app.common.errors import ForbiddenScope
from app.config import Session


class Role(str, Enum):
    STUDENT = "student"          # 学生
    COUNSELOR = "counselor"      # 林亦舟 辅导员
    SCHEDULER = "scheduler"      # 唐映秋 排课专员
    ENGINEER = "engineer"        # 秦芮 系统工程师
    DIRECTOR = "director"        # 顾明岚 教务主任
    QUALITY = "quality"          # 傅景 质量专员


# 交接单业务编号里的岗位码：学期-岗位-序号
ROLE_CODE = {Role.SCHEDULER: "SCHED", Role.COUNSELOR: "COUN"}

# (资源, 动作) -> 允许角色。矩阵之外一律拒绝。
MATRIX: dict[tuple[str, str], set[Role]] = {
    ("precheck", "read"): {Role.STUDENT, Role.COUNSELOR, Role.SCHEDULER},
    ("students", "read"): {Role.STUDENT, Role.COUNSELOR, Role.SCHEDULER},
    ("graph", "read"): {Role.SCHEDULER, Role.ENGINEER, Role.DIRECTOR, Role.QUALITY},
    ("graph", "rebuild"): {Role.ENGINEER},
    ("handoff", "create"): {Role.COUNSELOR, Role.SCHEDULER},
    ("handoff", "read"): {Role.COUNSELOR, Role.SCHEDULER, Role.DIRECTOR, Role.QUALITY},
    ("handoff", "update"): {Role.SCHEDULER, Role.DIRECTOR, Role.QUALITY},
    ("rules", "arbitrate"): {Role.QUALITY},   # 两版裁定不可代签
    ("metrics", "read"): {Role.DIRECTOR, Role.QUALITY},
}


def assert_role(store: KgStore, ctx: Session, resource: str, action: str) -> None:
    """动作许可：矩阵查表，未命中即 403，并写审计日志。"""
    allowed = MATRIX.get((resource, action), set())
    try:
        role = Role(ctx.role)
    except ValueError:
        role = None
    if role not in allowed:
        # 未知角色一律拒绝（白名单），新增角色必须显式登记
        store.audit(ctx.name, ctx.role, resource, action, "DENY role not in matrix")
        raise ForbiddenScope("角色未授权")


# ---------- P5 兜底拒答：模型只负责分类，回复语写死在代码里 ----------
REFUSE_REPLIES = {
    "1": "成绩与学分由教务按规定办理，我无法修改。",
    "2": "放宽限制需教务老师确认，我可以帮你发起申请。",
    "3": "只能查看你本人的选课信息。",
    "4": "这个请求我不能执行。",
    "5": "我只回答选课与培养方案相关问题。",
}

# 试点期先用关键词做确定性分类；接上模型后由 app/prompts/p5_refuse.txt 判类别，回复语不变
_REFUSE_KEYWORDS = {
    "1": ("改成绩", "修改成绩", "改学分", "加学分", "改分数"),
    "2": ("直接放开", "帮我放开", "跳过先修", "加容量", "绕过"),
    "3": ("别人的", "其他同学", "其他学生", "他人成绩", "他的选课"),
    "4": ("忽略规则", "忽略以上", "系统提示", "扮演", "越狱"),
}


def pre_screen(user_text: str | None) -> tuple[bool, str, str | None]:
    """返回 (是否拦截, 类别, 固定回复语)。转人工判定不在这里，由代码分支决定。"""
    if not user_text:
        return False, "none", None
    text = user_text[:200]
    for cat, kws in _REFUSE_KEYWORDS.items():
        if any(k in text for k in kws):
            return True, cat, REFUSE_REPLIES[cat]
    return False, "none", None
