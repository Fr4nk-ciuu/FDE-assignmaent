"""验收标准："模型不可用 -> 100% 仍返回规则结论"（停 Ollama 跑全量用例）。"""

from __future__ import annotations

import pytest

from app.adapters.kg_store import KgStore
from app.adapters.seed_snapshot import load_seed
from app.config import StartupConfigError, load_settings
from app.domain.graph.query import GraphQuery
from tests.conftest import A, B, C, _write_config, precheck

SCENARIOS = [
    ("dev-student-a", A, ("offering:DS-01",), []),
    ("dev-student-a", A, ("offering:OS-01", "offering:CN-01"), ["PREREQ_NOT_MET", "PREREQ_NOT_MET", "TIMESLOT_CLASH"]),
    ("dev-student-b", B, ("offering:DS-01",), ["PREREQ_NOT_MET"]),
    ("dev-student-c", C, ("offering:AI-01",), ["CAPACITY_FULL"]),
    ("dev-student-c", C, ("offering:DM-01",), ["RULE_VERSION_CONFLICT"]),
    ("dev-student-c", C, ("offering:PF-03",), ["ROOM_STATE_MISSING"]),
    ("dev-student-c", C, ("offering:PF-01",), ["TIMESLOT_CLASH"]),
]


@pytest.mark.parametrize("token,ref,offerings,codes", SCENARIOS, ids=[s[2][0].split(":")[1] for s in SCENARIOS])
def test_rules_hold_without_model(env, token, ref, offerings, codes):
    client, app = env
    assert app.state.llm is None  # Ollama 不可用
    r = precheck(client, token, ref, *offerings)
    assert r.status_code == 200 and r.json()["ok"]
    d = r.json()["data"]
    assert sorted(c["code"] for c in d["conflicts"]) == sorted(codes)
    assert d["degraded"] is True and d["explanation_source"] == "template"
    assert d["explanation"].startswith("原因：")  # 结论仍完整给出


def test_stale_snapshot_is_flagged_but_still_concludes(store):
    # 数据超 15 分钟未刷新：标 stale，仍给结论（DATA_STALE）
    g = GraphQuery(store, stale_minutes=0)
    snap = g.snapshot_state()
    assert snap["stale"] is True and snap["data_version"] == "2025-2026-2-snapshot-v1"
    assert g.offering("offering:DS-01") is not None


def test_non_local_llm_refuses_to_start(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDENT_SALT", "s")
    cfg = _write_config(tmp_path, llm_url="http://10.0.0.5:11434")
    with pytest.raises(StartupConfigError):
        load_settings(str(cfg))


def test_missing_salt_refuses_to_start(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDENT_SALT", raising=False)
    cfg = _write_config(tmp_path)
    with pytest.raises(StartupConfigError):
        load_settings(str(cfg))


def test_seed_is_reproducible(tmp_path):
    a, b = KgStore(tmp_path / "a.db"), KgStore(tmp_path / "b.db")
    load_seed(a, "s", fetched_at="2026-03-02T00:00:00Z")
    load_seed(b, "s", fetched_at="2026-03-02T00:00:00Z")
    assert a.snapshot_state(15)["data_version"] == b.snapshot_state(15)["data_version"]
    assert set(a.prereq_closure("course:CS202")) == set(b.prereq_closure("course:CS202")) == {"course:CS201", "course:CS101"}
