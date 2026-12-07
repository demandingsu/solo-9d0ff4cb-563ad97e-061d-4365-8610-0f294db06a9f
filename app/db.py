"""SQLite 键值存储：保存吊饰设计、学生实挂确认与最近一次算出的安装单快照。"""
from __future__ import annotations

import json
import sqlite3

from flask import current_app, g

KEY_DESIGN = "design"
KEY_ACTUAL = "actual"
# 数据版本：设计或实挂每次落库都 +1，用于判定异步计算结果是否已过期。
KEY_DATA_REV = "data_rev"
# 最近一次“可行最轻单”快照（仅在求解 status=ok 时更新），即学生手里的安装单。
KEY_PLAN_SNAPSHOT = "plan_snapshot"
# 最近一次权威计算结论（含无解/设计错误），任何状态都会记录。
KEY_PLAN_CONCLUSION = "plan_conclusion"
# 计算提交序号，单调递增，仅在结果通过版本守卫后递增。
KEY_PLAN_SEQ = "plan_seq"


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        g.db = conn
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db() -> None:
    conn = get_db()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kv ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    conn.commit()


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()
        if load_design() is None:
            from .seed import seed_design

            save_design(seed_design())
        if load_actual() is None:
            save_actual({})
        if load_data_rev() is None:
            _set_raw(KEY_DATA_REV, 1)
        if load_plan_seq() is None:
            _set_raw(KEY_PLAN_SEQ, 0)


def _load(key: str, default):
    row = get_db().execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def _save(key: str, value) -> None:
    conn = get_db()
    conn.execute(
        "INSERT INTO kv(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )
    conn.commit()


def _set_raw(key: str, value) -> None:
    """写入非 JSON 标量（整数版本号等）。"""
    conn = get_db()
    conn.execute(
        "INSERT INTO kv(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
    conn.commit()


def _get_raw_int(key: str, default: int = 0) -> int:
    row = get_db().execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return default


def load_design() -> dict | None:
    return _load(KEY_DESIGN, None)


def save_design(design: dict) -> None:
    _save(KEY_DESIGN, design)


def load_actual() -> dict | None:
    return _load(KEY_ACTUAL, None)


def save_actual(actual: dict) -> None:
    _save(KEY_ACTUAL, actual)


def load_data_rev() -> int:
    return _get_raw_int(KEY_DATA_REV, 1)


def bump_data_rev() -> int:
    """设计/实挂发生变更后调用：数据版本单调 +1 并返回新版本。"""
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        rev = _get_raw_int(KEY_DATA_REV, 1) + 1
        conn.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (KEY_DATA_REV, str(rev)),
        )
        conn.commit()
        return rev
    except Exception:
        conn.rollback()
        raise


def load_plan_seq() -> int:
    return _get_raw_int(KEY_PLAN_SEQ, 0)


def load_plan_snapshot() -> dict | None:
    return _load(KEY_PLAN_SNAPSHOT, None)


def save_plan_snapshot(snapshot: dict) -> None:
    _save(KEY_PLAN_SNAPSHOT, snapshot)


def load_plan_conclusion() -> dict | None:
    return _load(KEY_PLAN_CONCLUSION, None)


def save_plan_conclusion(conclusion: dict) -> None:
    _save(KEY_PLAN_CONCLUSION, conclusion)


def commit_compute(payload: dict, expected_rev: int) -> dict:
    """提交一次计算结果。

    带版本守卫：计算开始时看到的数据版本是 expected_rev；若提交前设计/实挂
    已被登记或撤销（版本前进），说明这是一轮“旧数据的迟到结果”，拒绝落库，
    避免旧结论覆盖新数据对应的安装单。

    返回 {"committed": bool, "data_rev": int, "snapshot_seq": int|None}。
    """
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        current_rev = _get_raw_int(KEY_DATA_REV, 1)
        if current_rev != expected_rev:
            conn.rollback()
            return {
                "committed": False,
                "reason": "data_rev_mismatch",
                "data_rev": current_rev,
                "snapshot_seq": None,
            }

        seq = _get_raw_int(KEY_PLAN_SEQ, 0) + 1
        payload = dict(payload)
        payload["snapshot_seq"] = seq
        payload["data_rev"] = current_rev

        result = payload.get("result") or {}
        if result.get("status") == "ok" and isinstance(result.get("plan"), dict):
            snapshot = {
                "schema": 1,
                "seq": seq,
                "committed_at": payload.get("committed_at"),
                "data_rev": current_rev,
                "design_fingerprint": payload.get("design_fingerprint"),
                "actual_fingerprint": payload.get("actual_fingerprint"),
                "result": result,
            }
            conn.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (KEY_PLAN_SNAPSHOT, json.dumps(snapshot, ensure_ascii=False)),
            )

        conclusion = {
            "seq": seq,
            "committed_at": payload.get("committed_at"),
            "data_rev": current_rev,
            "req_seq": payload.get("req_seq"),
            "status": result.get("status"),
            "result": result,
        }
        conn.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (KEY_PLAN_CONCLUSION, json.dumps(conclusion, ensure_ascii=False)),
        )
        conn.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (KEY_PLAN_SEQ, str(seq)),
        )
        conn.commit()
        return {"committed": True, "data_rev": current_rev, "snapshot_seq": seq}
    except Exception:
        conn.rollback()
        raise
