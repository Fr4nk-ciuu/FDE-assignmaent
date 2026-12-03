"""冲突明细结构与四类转人工原因。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 四类必须转人工的情形（技术方案 5.2），全部由代码分支决定，不由模型判断
MANUAL_REASONS = {
    "ROOM_STATE_MISSING": "场地状态缺失，请人工核对场地占用",
    "ROOM_STATE_ABNORMAL": "场地状态异常，已暂停建议，请人工核对",
    "RULE_VERSION_CONFLICT": "两版规则并存，已两版并附上报，不自行合并",
    "NO_CLAUSE": "资料缺依据（条款缺失），不出建议",
}


@dataclass
class Conflict:
    """一条冲突明细。basis 是"依据的原记录"，pending 是"待确认的字段"。"""

    type: str
    code: str
    offering: str
    msg: str
    basis: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    manual: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = {
            "type": self.type,
            "code": self.code,
            "offering": self.offering,
            "msg": self.msg,
            "basis": self.basis,
            "pending": self.pending,
            "manual": self.manual,
        }
        if self.extra:
            d["extra"] = self.extra
        return d
