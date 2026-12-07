"""SQLite 键值存储：保存吊饰设计与学生实挂确认记录。"""
from __future__ import annotations

import json
import sqlite3

from flask import current_app, g

KEY_DESIGN = "design"
KEY_ACTUAL = "actual"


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


def load_design() -> dict | None:
    return _load(KEY_DESIGN, None)


def save_design(design: dict) -> None:
    _save(KEY_DESIGN, design)


def load_actual() -> dict | None:
    return _load(KEY_ACTUAL, None)


def save_actual(actual: dict) -> None:
    _save(KEY_ACTUAL, actual)
