"""归因子系统的持久化仓库：与通用模块共用同一个 SQLite 文件，独立建表。

所有实体（词表发布、归因回执、打分通知、复核待办、换版申请、事件）都以
JSON 快照整存整取；发布与回执一旦写入即不可变，状态流转只追加事件或更新
任务自己的状态字段，回执中的当时词与得分永不被覆盖。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.store import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS attr_release (
    code TEXT PRIMARY KEY,
    seq INTEGER UNIQUE NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attr_receipt (
    no TEXT PRIMARY KEY,
    seq INTEGER UNIQUE NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attr_notice (
    no TEXT PRIMARY KEY,
    seq INTEGER UNIQUE NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attr_task (
    no TEXT PRIMARY KEY,
    seq INTEGER UNIQUE NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attr_request (
    no TEXT PRIMARY KEY,
    seq INTEGER UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attr_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT,
    payload TEXT NOT NULL
);
"""


def canonical_v1_release() -> dict[str, Any]:
    """历史原词表 KW-V1：退货与退货退款同时命中的那份发布。

    口径为「重叠取最长」：同一句「退货退款」里两条重叠命中都留痕，
    但合计只计最长词条「退货退款」的 60 分；阈值 70，故该结果落入低分复核。
    """
    return {
        "code": "KW-V1",
        "seq": 1,
        "name": "原退货词表（历史发布）",
        "version": "v1",
        "round": 1,
        "status": "active",
        "overlap_policy": "longest_span",
        "overlap_policy_label": "重叠取最长：重叠区间只计最长命中词条，短词留痕不计分",
        "low_threshold": 70,
        "published_by": "负责人",
        "published_at": "2026-09-01T09:00:00+08:00",
        "note": "历史词表：退货与退货退款同时命中；重叠词条严格按本次发布给出的命中口径计分。",
        "model_ack": {
            "model_version": "model-kg-2026-08",
            "confirmed_by": "模型侧",
            "confirmed_at": "2026-09-01T09:05:00+08:00",
            "score_confirmed": True,
        },
        "terms": [
            {
                "term_id": "KW-001",
                "keyword": "退货",
                "category": "退货咨询",
                "weight": 40,
                "match_mode": "contains",
                "priority": 10,
                "order": 0,
            },
            {
                "term_id": "KW-002",
                "keyword": "退货退款",
                "category": "退货退款",
                "weight": 60,
                "match_mode": "contains",
                "priority": 20,
                "order": 1,
            },
        ],
    }


class AttributionRepository:
    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path else store.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
        self._seed_canonical()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """进程内串行化的写事务（BEGIN IMMEDIATE）。"""
        with self._lock, closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    def _seed_canonical(self) -> None:
        with closing(self.connect()) as db:
            count = db.execute("SELECT COUNT(*) FROM attr_release").fetchone()[0]
            if count:
                return
            release = canonical_v1_release()
            db.execute(
                "INSERT INTO attr_release (code, seq, payload, created_at) VALUES (?,?,?,?)",
                (release["code"], release["seq"], json.dumps(release, ensure_ascii=False),
                 release["published_at"]),
            )
            db.execute(
                "INSERT INTO attr_event (ts, kind, ref, payload) VALUES (?,?,?,?)",
                (release["published_at"], "release.publish", release["code"],
                 json.dumps({"seed": True, "code": release["code"]}, ensure_ascii=False)),
            )
            db.commit()

    # ---------- 通用 JSON 表读写 ----------

    @staticmethod
    def _row_to_payload(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return json.loads(row["payload"]) if row else None

    def next_seq(self, table: str) -> int:
        with closing(self.connect()) as db:
            row = db.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()
            return int(row[0])

    KEY_COLUMNS = {
        "attr_release": "code",
        "attr_receipt": "no",
        "attr_notice": "no",
        "attr_task": "no",
        "attr_request": "no",
    }

    def put(self, table: str, key: str, seq: int, payload: dict[str, Any],
            created_at: str, extra: dict[str, Any] | None = None,
            conn: sqlite3.Connection | None = None) -> None:
        key_column = self.KEY_COLUMNS[table]
        if table == "attr_request":
            kind = (extra or {}).get("kind", "request")
            sql = ("INSERT INTO attr_request (no, seq, kind, payload, created_at) "
                   "VALUES (?,?,?,?,?)")
            params = (key, seq, kind, json.dumps(payload, ensure_ascii=False), created_at)
        else:
            sql = (f"INSERT INTO {table} ({key_column}, seq, payload, created_at) "
                   "VALUES (?,?,?,?)")
            params = (key, seq, json.dumps(payload, ensure_ascii=False), created_at)
        if conn is not None:
            conn.execute(sql, params)
        else:
            with closing(self.connect()) as db:
                db.execute(sql, params)
                db.commit()

    def update_payload(self, table: str, key: str, payload: dict[str, Any],
                       conn: sqlite3.Connection | None = None) -> None:
        key_column = self.KEY_COLUMNS[table]
        sql = f"UPDATE {table} SET payload=? WHERE {key_column}=?"
        params = (json.dumps(payload, ensure_ascii=False), key)
        if conn is not None:
            conn.execute(sql, params)
        else:
            with closing(self.connect()) as db:
                db.execute(sql, params)
                db.commit()

    def get(self, table: str, key: str) -> dict[str, Any] | None:
        key_column = self.KEY_COLUMNS[table]
        with closing(self.connect()) as db:
            row = db.execute(
                f"SELECT payload FROM {table} WHERE {key_column}=?", (key,)
            ).fetchone()
            return self._row_to_payload(row)

    def get_by_code(self, code: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload FROM attr_release WHERE code=?", (code,)).fetchone()
            return self._row_to_payload(row)

    def list_table(self, table: str, *, where: str = "", params: tuple[Any, ...] = (),
                   order: str = "seq ASC") -> list[dict[str, Any]]:
        sql = f"SELECT payload FROM {table} {where} ORDER BY {order}"
        with closing(self.connect()) as db:
            rows = db.execute(sql, params).fetchall()
            return [json.loads(r["payload"]) for r in rows]

    def list_releases(self) -> list[dict[str, Any]]:
        return self.list_table("attr_release", order="seq ASC")

    def active_release(self) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM attr_release WHERE json_extract(payload, '$.status') = 'active' "
                "ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            return self._row_to_payload(row)

    def supersede_active(self, conn: sqlite3.Connection, except_code: str) -> None:
        conn.execute(
            "UPDATE attr_release SET payload = json_set(payload, '$.status', 'superseded') "
            "WHERE json_extract(payload, '$.status') = 'active' AND code != ?",
            (except_code,),
        )

    def find_receipt_by_idempotency(self, key: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM attr_receipt WHERE json_extract(payload, '$.idempotency_key') = ? "
                "LIMIT 1", (key,),
            ).fetchone()
            return self._row_to_payload(row)

    def find_notice_by_external_no(self, external_no: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM attr_notice WHERE no=? OR json_extract(payload, '$.external_no') = ?",
                (external_no, external_no),
            ).fetchone()
            return self._row_to_payload(row)

    def latest_receipt_for_case_release(self, case_id: str, release_code: str) -> dict[str, Any] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT payload FROM attr_receipt WHERE json_extract(payload, '$.case_id') = ? "
                "AND json_extract(payload, '$.release_code') = ? ORDER BY seq DESC LIMIT 1",
                (case_id, release_code),
            ).fetchone()
            return self._row_to_payload(row)

    def add_event(self, kind: str, ref: str | None, payload: dict[str, Any],
                  ts: str | None = None, conn: sqlite3.Connection | None = None) -> None:
        from app.attribution.service import now_iso  # 避免循环导入

        sql = "INSERT INTO attr_event (ts, kind, ref, payload) VALUES (?,?,?,?)"
        params = (ts or now_iso(), kind, ref, json.dumps(payload, ensure_ascii=False))
        if conn is not None:
            conn.execute(sql, params)
        else:
            with closing(self.connect()) as db:
                db.execute(sql, params)
                db.commit()

    def list_events(self, limit: int = 200) -> list[dict[str, Any]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT ts, kind, ref, payload FROM attr_event ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [
                {"ts": r["ts"], "kind": r["kind"], "ref": r["ref"],
                 "payload": json.loads(r["payload"])}
                for r in rows
            ]

    def stats(self) -> dict[str, int]:
        with closing(self.connect()) as db:
            def count(table: str) -> int:
                return int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            tasks = self.list_table("attr_task")
            return {
                "releases": count("attr_release"),
                "receipts": count("attr_receipt"),
                "notices": count("attr_notice"),
                "tasks": count("attr_task"),
                "tasks_pending": sum(1 for t in tasks if t.get("status") == "待领取"),
                "tasks_claimed": sum(1 for t in tasks if t.get("status") == "已领取"),
                "tasks_done": sum(1 for t in tasks if t.get("status") == "已办结"),
                "requests": count("attr_request"),
                "events": count("attr_event"),
            }
