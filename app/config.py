"""配置加载：config.yaml 是唯一配置入口，禁止在代码里写死地址、模型名或盐。

环境变量覆盖规则（技术方案 6 数据红线）：
    STUDENT_SALT  -> privacy.student_salt   盐只从环境注入，不入库不入日志
    APP_CONFIG    -> 配置文件路径（默认仓库根目录 config.yaml）
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import yaml

_ALLOWED_LLM_HOSTS = {"127.0.0.1", "localhost"}


class StartupConfigError(Exception):
    """配置不满足硬约束时拒绝启动（例如模型地址不在本机）。"""


@dataclass(frozen=True)
class LlmConfig:
    provider: str
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout_s: float


@dataclass(frozen=True)
class KgConfig:
    db_path: Path
    stale_minutes: int
    on_date: str  # 判定日：规则版本与场地状态都按这一天判定；缺省取今天


@dataclass(frozen=True)
class Session:
    """预置会话：试点期由运维签发，真实环境对接学校统一认证。

    角色、本人 ref、所带班级全部来自服务端会话，请求体里同名字段一律无效。
    """

    token: str
    name: str
    role: str
    own_student_ref: str | None = None
    class_ids: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    request_timeout_s: int
    llm: LlmConfig
    kg: KgConfig
    student_salt: str
    sessions: dict[str, Session]
    retention_days: int  # privacy.retention_days：评价/审计/事件记录的保留天数


def _today() -> str:
    from datetime import date

    return date.today().isoformat()


def student_ref(salt: str, student_id: str) -> str:
    """学号 -> 盐化哈希 student_ref。入库与日志只用这个值。"""
    return hashlib.sha256((salt + student_id).encode("utf-8")).hexdigest()


def _resolve(base_dir: Path, p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else (base_dir / path).resolve()


@lru_cache(maxsize=8)
def load_settings(path: str | None = None) -> Settings:
    path = path or os.environ.get("APP_CONFIG", "config.yaml")
    path = str(Path(path).resolve())
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    base_dir = Path(path).parent

    salt = os.environ.get("STUDENT_SALT")
    if not salt:
        # 配置里写的是占位符 ${STUDENT_SALT}；未注入时只在本地开发允许回退到 dev 值
        salt = str(raw["privacy"]["student_salt"])
        if salt.startswith("${"):
            raise StartupConfigError("未设置环境变量 STUDENT_SALT，拒绝启动")

    llm = raw["llm"]
    host = urlparse(llm["base_url"]).hostname
    if llm.get("provider", "ollama") != "ollama" or host not in _ALLOWED_LLM_HOSTS:
        # 本地部署要求：模型出网一律拒绝
        raise StartupConfigError(f"llm.base_url 必须是本机地址，当前 host={host!r}")

    sessions: dict[str, Session] = {}
    for item in raw.get("sessions", []):
        own = student_ref(salt, item["student_id"]) if item.get("student_id") else None
        s = Session(
            token=item["token"],
            name=item["name"],
            role=item["role"],
            own_student_ref=own,
            class_ids=tuple(item.get("class_ids", [])),
        )
        sessions[s.token] = s

    return Settings(
        host=raw["server"]["host"],
        port=int(raw["server"]["port"]),
        request_timeout_s=int(raw["server"]["request_timeout_s"]),
        llm=LlmConfig(
            provider=llm.get("provider", "ollama"),
            base_url=llm["base_url"],
            model=llm["model"],
            temperature=float(llm.get("temperature", 0.1)),
            max_tokens=int(llm.get("max_tokens", 220)),
            timeout_s=float(llm.get("timeout_s", 4)),
        ),
        kg=KgConfig(
            db_path=_resolve(base_dir, raw["kg"]["db_path"]),
            stale_minutes=int(raw["kg"].get("stale_minutes", 15)),
            on_date=str(raw["kg"].get("on_date") or _today()),
        ),
        student_salt=salt,
        sessions=sessions,
        retention_days=int(raw.get("privacy", {}).get("retention_days", 90)),
    )
