"""测试夹具：临时配置 + 临时 kg.db + 无模型（Ollama 指向关闭端口，强制降级模式）。"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.adapters.kg_store import KgStore
from app.adapters.seed_snapshot import load_seed
from app.config import student_ref
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
SALT = "test-salt"
TERM = "2025-2026-2"

A = student_ref(SALT, "20240101")  # 已修 CS101/MA101/EN101，无在选
B = student_ref(SALT, "20240102")  # CS101 未通过
C = student_ref(SALT, "20240103")  # 已修 CS101/CS201，在选 DS-02


def _write_config(tmp_path: Path, llm_url: str = "http://127.0.0.1:9") -> Path:
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    raw["kg"]["db_path"] = str(tmp_path / "kg.db")
    raw["llm"]["base_url"] = llm_url
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    """返回 (client, app)；数据库已装载种子数据，模型不可用。"""
    monkeypatch.setenv("STUDENT_SALT", SALT)
    cfg = _write_config(tmp_path)
    app = create_app(str(cfg))
    with TestClient(app) as client:
        load_seed(app.state.store, SALT)
        yield client, app


def precheck(client: TestClient, token: str, ref: str, *offerings: str, query_text: str | None = None, **extra):
    body = {"student_ref": ref, "term": TERM, "offering_ids": list(offerings), **extra}
    if query_text:
        body["query_text"] = query_text
    return client.post("/api/v1/precheck", json=body, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def store(tmp_path) -> KgStore:
    s = KgStore(tmp_path / "unit.db")
    load_seed(s, SALT)
    return s
