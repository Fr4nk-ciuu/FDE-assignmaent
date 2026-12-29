"""SQLite 知识图谱存储（技术方案 4.2）。

只做 SQL 读写，不含业务语义；语义查询在 domain/graph/query.py。
三张图谱表（nodes / edges / rule_versions）+ 快照元信息 + 交接单 + 审计 + 事件。
学生不是图谱节点：学籍与选课记录只以 student_ref 存放在快照表里。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
  id       TEXT PRIMARY KEY,
  type     TEXT NOT NULL,
  props    TEXT NOT NULL DEFAULT '{}',
  version  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
  src     TEXT NOT NULL,
  rel     TEXT NOT NULL,
  dst     TEXT NOT NULL,
  props   TEXT NOT NULL DEFAULT '{}',
  version TEXT NOT NULL,
  PRIMARY KEY (src, rel, dst)
);
CREATE INDEX IF NOT EXISTS idx_edges_out ON edges(src, rel);
CREATE INDEX IF NOT EXISTS idx_edges_in  ON edges(dst, rel);

CREATE TABLE IF NOT EXISTS rule_versions (
  clause_id      TEXT NOT NULL,
  effective_from TEXT NOT NULL,
  effective_to   TEXT,
  text           TEXT NOT NULL,
  version        TEXT NOT NULL,
  PRIMARY KEY (clause_id, effective_from)
);

CREATE TABLE IF NOT EXISTS snapshot_meta (
  source     TEXT PRIMARY KEY,
  fetched_at TEXT NOT NULL,
  version    TEXT NOT NULL
);

-- 学籍快照：只有"是否通过 + 学分"，原始分数不进库（数据红线）
CREATE TABLE IF NOT EXISTS student_records (
  student_ref TEXT NOT NULL,
  course_id   TEXT NOT NULL,
  passed      INTEGER NOT NULL,
  credits     REAL NOT NULL DEFAULT 0,
  version     TEXT NOT NULL,
  PRIMARY KEY (student_ref, course_id)
);

-- 教务快照：学生当前已选开课班
CREATE TABLE IF NOT EXISTS enrollments (
  student_ref TEXT NOT NULL,
  offering_id TEXT NOT NULL,
  version     TEXT NOT NULL,
  PRIMARY KEY (student_ref, offering_id)
);

-- 学籍快照：专业 / 年级 / 班级（不含姓名、学号）
CREATE TABLE IF NOT EXISTS student_profile (
  student_ref TEXT PRIMARY KEY,
  major       TEXT NOT NULL,
  grade       TEXT NOT NULL,
  class_id    TEXT NOT NULL,
  version     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handoffs (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  biz_no             TEXT NOT NULL UNIQUE,
  doc_version        TEXT NOT NULL,
  status             TEXT NOT NULL,
  open_items         TEXT NOT NULL,
  owner              TEXT NOT NULL,
  role_code          TEXT NOT NULL,
  student_ref        TEXT NOT NULL,
  term               TEXT NOT NULL,
  offering_ids       TEXT NOT NULL DEFAULT '[]',
  suggestion         TEXT NOT NULL DEFAULT '[]',
  facts_cited        TEXT NOT NULL DEFAULT '[]',
  reject_reason_code TEXT,
  signed_by          TEXT,
  registered_at      TEXT NOT NULL,
  confirmed_at       TEXT,
  updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS biz_sequences (
  term       TEXT NOT NULL,
  role_code  TEXT NOT NULL,
  last_seq   INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (term, role_code)
);

CREATE TABLE IF NOT EXISTS audit_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  at         TEXT NOT NULL,
  actor      TEXT NOT NULL,
  role       TEXT NOT NULL,
  resource   TEXT NOT NULL,
  action     TEXT NOT NULL,
  detail     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  at         TEXT NOT NULL,
  kind       TEXT NOT NULL,
  payload    TEXT NOT NULL DEFAULT '{}'
);
"""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class KgStore:
    def __init__(self, db_path: str | Path) -> None:
        self.path = str(db_path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def init_schema(self) -> None:
        with self.conn() as c:
            c.executescript(SCHEMA)

    # ---------- 图谱只读 ----------
    def node(self, node_id: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT id, type, props, version FROM nodes WHERE id=?", (node_id,)).fetchone()
        return _node(r) if r else None

    def out_edges(self, src: str, rel: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT src, rel, dst, props FROM edges WHERE src=? AND rel=?", (src, rel)).fetchall()
        return [dict(r) | {"props": json.loads(r["props"])} for r in rows]

    def in_edges(self, dst: str, rel: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT src, rel, dst, props FROM edges WHERE dst=? AND rel=?", (dst, rel)).fetchall()
        return [dict(r) | {"props": json.loads(r["props"])} for r in rows]

    def prereq_closure(self, course_id: str, max_depth: int = 6) -> list[str]:
        """先修闭包：递归 CTE，depth 上限防止脏数据形成的环（技术方案 4.3）。"""
        with self.conn() as c:
            rows = c.execute(
                """
                WITH RECURSIVE pre(course_id, depth) AS (
                  SELECT dst, 1 FROM edges WHERE src = :course_id AND rel = 'PREREQUISITE_OF'
                  UNION
                  SELECT e.dst, p.depth + 1
                  FROM edges e JOIN pre p ON e.src = p.course_id
                  WHERE e.rel = 'PREREQUISITE_OF' AND p.depth < :max_depth
                )
                SELECT DISTINCT course_id FROM pre ORDER BY course_id
                """,
                {"course_id": course_id, "max_depth": max_depth},
            ).fetchall()
        return [r["course_id"] for r in rows]

    def rule_versions_on(self, clause_id: str, on_date: str) -> list[dict[str, Any]]:
        """某条款在 on_date 当天生效的所有版本；多于 1 条即"两版并存"。"""
        with self.conn() as c:
            rows = c.execute(
                """
                SELECT clause_id, effective_from, effective_to, text, version
                FROM rule_versions
                WHERE clause_id = ? AND effective_from <= ?
                  AND (effective_to IS NULL OR effective_to >= ?)
                ORDER BY effective_from
                """,
                (clause_id, on_date, on_date),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- 快照只读 ----------
    def student_records(self, student_ref: str) -> dict[str, bool]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT course_id, passed FROM student_records WHERE student_ref=?", (student_ref,)
            ).fetchall()
        return {r["course_id"]: bool(r["passed"]) for r in rows}

    def enrollments(self, student_ref: str) -> list[str]:
        with self.conn() as c:
            rows = c.execute("SELECT offering_id FROM enrollments WHERE student_ref=?", (student_ref,)).fetchall()
        return [r["offering_id"] for r in rows]

    def student_profile(self, student_ref: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute(
                "SELECT student_ref, major, grade, class_id FROM student_profile WHERE student_ref=?",
                (student_ref,),
            ).fetchone()
        return dict(r) if r else None

    def snapshot_state(self, stale_minutes: int) -> dict[str, Any]:
        """返回数据版本与快照年龄；任一来源超期即 stale。"""
        with self.conn() as c:
            rows = c.execute("SELECT source, fetched_at, version FROM snapshot_meta").fetchall()
        if not rows:
            return {"data_version": None, "fetched_at": None, "age_minutes": None, "stale": True}
        oldest = min(r["fetched_at"] for r in rows)
        fetched = datetime.strptime(oldest, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - fetched).total_seconds() / 60
        return {
            "data_version": rows[0]["version"],
            "fetched_at": oldest,
            "age_minutes": round(age, 1),
            "stale": age > stale_minutes,
        }

    # ---------- 快照写入（由 adapters/seed_snapshot.py 调用） ----------
    def replace_snapshot(self, nodes: list[dict], edges: list[dict], version: str, fetched_at: str | None = None) -> None:
        fetched_at = fetched_at or utcnow_iso()
        with self.conn() as c:
            c.execute("DELETE FROM nodes")
            c.execute("DELETE FROM edges")
            c.executemany(
                "INSERT INTO nodes(id, type, props, version) VALUES (?,?,?,?)",
                [(n["id"], n["type"], json.dumps(n.get("props", {}), ensure_ascii=False), version) for n in nodes],
            )
            c.executemany(
                "INSERT INTO edges(src, rel, dst, props, version) VALUES (?,?,?,?,?)",
                [
                    (e["src"], e["rel"], e["dst"], json.dumps(e.get("props", {}), ensure_ascii=False), version)
                    for e in edges
                ],
            )
            c.execute(
                "INSERT OR REPLACE INTO snapshot_meta(source, fetched_at, version) VALUES ('kg', ?, ?)",
                (fetched_at, version),
            )
            c.execute(
                "INSERT OR REPLACE INTO snapshot_meta(source, fetched_at, version) VALUES ('sis', ?, ?)",
                (fetched_at, version),
            )
            c.execute(
                "INSERT OR REPLACE INTO snapshot_meta(source, fetched_at, version) VALUES ('edu', ?, ?)",
                (fetched_at, version),
            )

    def replace_rule_versions(self, rows: list[dict], version: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM rule_versions")
            c.executemany(
                "INSERT INTO rule_versions(clause_id, effective_from, effective_to, text, version) VALUES (?,?,?,?,?)",
                [(r["clause_id"], r["effective_from"], r.get("effective_to"), r["text"], version) for r in rows],
            )

    def replace_students(self, records: list[dict], enrollments: list[dict], profiles: list[dict], version: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM student_records")
            c.execute("DELETE FROM enrollments")
            c.execute("DELETE FROM student_profile")
            c.executemany(
                "INSERT INTO student_records(student_ref, course_id, passed, credits, version) VALUES (?,?,?,?,?)",
                [(r["student_ref"], r["course_id"], int(r["passed"]), r.get("credits", 0), version) for r in records],
            )
            c.executemany(
                "INSERT INTO enrollments(student_ref, offering_id, version) VALUES (?,?,?)",
                [(e["student_ref"], e["offering_id"], version) for e in enrollments],
            )
            c.executemany(
                "INSERT INTO student_profile(student_ref, major, grade, class_id, version) VALUES (?,?,?,?,?)",
                [(p["student_ref"], p["major"], p["grade"], p["class_id"], version) for p in profiles],
            )

    # ---------- 审计 / 事件 ----------
    def audit(self, actor: str, role: str, resource: str, action: str, detail: str = "") -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO audit_log(at, actor, role, resource, action, detail) VALUES (?,?,?,?,?,?)",
                (utcnow_iso(), actor, role, resource, action, detail),
            )

    def record_event(self, kind: str, payload: dict | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO events(at, kind, payload) VALUES (?,?,?)",
                (utcnow_iso(), kind, json.dumps(payload or {}, ensure_ascii=False)),
            )

    def event_counts(self) -> dict[str, int]:
        with self.conn() as c:
            rows = c.execute("SELECT kind, COUNT(*) AS n FROM events GROUP BY kind").fetchall()
        return {r["kind"]: r["n"] for r in rows}

    # ---------- 交接单 ----------
    def create_handoff(self, h: dict[str, Any]) -> str:
        now = utcnow_iso()
        with self.conn() as c:
            # 单调序号表 + 写事务，避免按 COUNT 取号时因删除/并发产生重号；
            # 兼容旧库：首次使用取已存在交接单的最大序号作为起点。
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT last_seq FROM biz_sequences WHERE term=? AND role_code=?",
                (h["term"], h["role_code"]),
            ).fetchone()
            existing = c.execute(
                "SELECT MAX(CAST(substr(biz_no, -4) AS INTEGER)) AS n FROM handoffs WHERE term=? AND role_code=?",
                (h["term"], h["role_code"]),
            ).fetchone()
            seq = max(row["last_seq"] if row else 0, existing["n"] or 0) + 1
            c.execute(
                "INSERT INTO biz_sequences(term, role_code, last_seq) VALUES (?,?,?) "
                "ON CONFLICT(term, role_code) DO UPDATE SET last_seq=excluded.last_seq",
                (h["term"], h["role_code"], seq),
            )
            biz_no = f"{h['term']}-{h['role_code']}-{seq:04d}"
            c.execute(
                """
                INSERT INTO handoffs(biz_no, doc_version, status, open_items, owner, role_code, student_ref, term,
                                      offering_ids, suggestion, facts_cited, registered_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    biz_no, h["doc_version"], h["status"], h["open_items"], h["owner"], h["role_code"], h["student_ref"], h["term"],
                    json.dumps(h["offering_ids"], ensure_ascii=False),
                    json.dumps(h["suggestion"], ensure_ascii=False),
                    json.dumps(h["facts_cited"], ensure_ascii=False),
                    now, now,
                ),
            )
            return biz_no

    def get_handoff(self, biz_no: str) -> dict[str, Any] | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM handoffs WHERE biz_no=?", (biz_no,)).fetchone()
        return _handoff(r) if r else None

    def update_handoff(self, biz_no: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"status", "reject_reason_code", "signed_by", "owner", "confirmed_at"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return self.get_handoff(biz_no)
        fields["updated_at"] = utcnow_iso()
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE handoffs SET {sets} WHERE biz_no=?", (*fields.values(), biz_no))
        return self.get_handoff(biz_no)

    # ---------- 数据保留（privacy.retention_days） ----------
    def purge_expired(self, retention_days: int, now: str | None = None) -> dict[str, int]:
        """清理超过保留期的审计 / 事件 / 交接单记录。

        只允许由运维脚本显式调用，不在请求链路上自动删除，避免误删正在处理的数据。
        时间均为 UTC 的 ISO 字符串，字典序与时间序一致，可直接比较。
        """
        if retention_days <= 0:
            raise ValueError("retention_days 必须为正整数")
        from datetime import datetime, timedelta

        now_iso = now or utcnow_iso()
        now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
        cutoff = (now_dt - timedelta(days=retention_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        deleted: dict[str, int] = {}
        with self.conn() as c:
            for table, column in (("audit_log", "at"), ("events", "at"), ("handoffs", "registered_at")):
                cur = c.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
                deleted[table] = cur.rowcount
        return deleted


def _node(r: sqlite3.Row) -> dict[str, Any]:
    return {"id": r["id"], "type": r["type"], "props": json.loads(r["props"]), "version": r["version"]}


def _handoff(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k in ("offering_ids", "suggestion", "facts_cited"):
        d[k] = json.loads(d[k])
    return d
