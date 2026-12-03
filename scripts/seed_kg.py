"""装载知识图谱快照：python -m scripts.seed_kg

读取 config.yaml 的 db 路径与 STUDENT_SALT，把一个专业的合成数据装进 SQLite。
装完会打印三张试点学生卡的 student_ref，方便直接调接口。
"""

from __future__ import annotations

import os
import sys

from app.adapters.kg_store import KgStore
from app.adapters.seed_snapshot import load_seed
from app.config import StartupConfigError, load_settings, student_ref


def main() -> int:
    if not os.environ.get("STUDENT_SALT"):
        os.environ["STUDENT_SALT"] = "dev-salt-仅本地试点"  # 本地开发兜底；生产必须显式注入
    try:
        settings = load_settings()
    except StartupConfigError as exc:
        print(f"[seed] 配置错误：{exc}")
        return 2
    store = KgStore(settings.kg.db_path)
    load_seed(store, settings.student_salt)
    print(f"[seed] 已装载 {settings.kg.db_path}")
    for sid in ("20240101", "20240102", "20240103"):
        print(f"  学号 {sid} -> student_ref {student_ref(settings.student_salt, sid)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
