"""按 privacy.retention_days 清理过期数据：python -m scripts.purge_expired

只由运维显式执行（例如计划任务），服务运行时不会自动删除。
需要与服务使用相同的 STUDENT_SALT / APP_CONFIG，确保指向同一个数据库。
"""

from __future__ import annotations

import sys

from app.adapters.kg_store import KgStore
from app.config import StartupConfigError, load_settings


def main() -> int:
    try:
        settings = load_settings()
    except StartupConfigError as exc:
        print(f"[purge] 配置错误：{exc}")
        return 2
    deleted = KgStore(settings.kg.db_path).purge_expired(settings.retention_days)
    print(f"[purge] 保留期 {settings.retention_days} 天，已清理：{deleted}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
