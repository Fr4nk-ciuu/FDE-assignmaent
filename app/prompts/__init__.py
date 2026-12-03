"""提示词随代码入库、带版本号（提示词设计 1.2 / 10）。

按名字加载纯文本模板：load_prompt("p2_explain") -> p2_explain.txt。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_DIR = Path(__file__).parent


@lru_cache(maxsize=16)
def load_prompt(name: str) -> str:
    """返回提示词原文；文件不存在直接抛 FileNotFoundError，启动期就能发现。"""
    return (_DIR / f"{name}.txt").read_text(encoding="utf-8")
