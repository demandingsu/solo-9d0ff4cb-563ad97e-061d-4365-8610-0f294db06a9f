"""安装单异步复核/计算接口。

- GET /api/plan/fragment?seq=N：按**当前**设计与实挂跑一次权威求解，
  返回可直接替换 #plan-region 的 HTML 片段；响应头回显 seq 与数据版本，
  并通过 db.commit_compute 的版本守卫拒绝过期数据的落库。
- GET /api/plan/state：返回旧单复核结论的 JSON（供调试/自测）。

实挂登记/撤销仍走 /actual/<rod_id> 表单路由（同一路由按 Accept 协商 JSON），
保证无 JS 的传统表单与既有测试行为不变。
"""
from __future__ import annotations

import os
import time

from flask import Blueprint, current_app, jsonify, render_template, request

from . import db, plan_state
from .solver import solve

bp = Blueprint("plan_api", __name__)


def _delay_ms() -> int:
    """演示/自测用的人为计算延迟（毫秒）。

    仅在应用配置 PLAN_DEMO_HOOK 开启（或环境变量 PLAN_DEMO=1）时才接受
    ?delay_ms=；PLAN_COMPUTE_DELAY_MS 可给所有计算加固定延迟，用于现场演示
    “正在计算”与旧结果迟到。默认生产/Compose 行为延迟为 0。
    """
    configured = current_app.config.get("PLAN_COMPUTE_DELAY_MS")
    if configured is None:
        configured = os.environ.get("PLAN_COMPUTE_DELAY_MS", "0")
    try:
        delay = int(configured)
    except (TypeError, ValueError):
        delay = 0
    hook_on = current_app.config.get("PLAN_DEMO_HOOK", os.environ.get("PLAN_DEMO") == "1")
    if hook_on:
        try:
            delay += int(request.args.get("delay_ms", "0"))
        except (TypeError, ValueError):
            pass
    return max(0, min(delay, 10_000))


@bp.get("/api/plan/state")
def plan_state_endpoint():
    design = db.load_design()
    actual = db.load_actual() or {}
    snapshot = db.load_plan_snapshot()
    review = plan_state.review_last_plan(snapshot, design, actual)
    return jsonify({
        "data_rev": db.load_data_rev(),
        "snapshot_seq": (snapshot or {}).get("seq"),
        "review": {
            "state": review["state"],
            "reasons": review["reasons"],
            "snapshot_seq": review["snapshot_seq"],
            "checked_at": review["checked_at"],
        },
        "has_reuse_view": review["view"] is not None,
    })


@bp.get("/api/plan/fragment")
def plan_fragment():
    req_seq = 0
    try:
        req_seq = int(request.args.get("seq", "0"))
    except (TypeError, ValueError):
        req_seq = 0

    delay = _delay_ms()

    design = db.load_design()
    actual = db.load_actual() or {}
    expected_rev = db.load_data_rev()
    previous_snapshot = db.load_plan_snapshot()

    # 延迟放在数据/版本读取之后、求解之前：模拟“基于旧数据的慢计算”，
    # 以便演示登记/撤销后旧结果迟到时的版本守卫与前端 seq 守卫。
    if delay:
        time.sleep(delay / 1000.0)

    # 唯一权威更新来源：只用当前设计 + 当前实挂算出的最轻单/无解结论。
    result = solve(design or {"rods": [], "weights": []}, actual)

    payload = {
        "req_seq": req_seq,
        "committed_at": plan_state.now_iso(),
        "design_fingerprint": plan_state.fingerprint(design),
        "actual_fingerprint": plan_state.fingerprint(actual),
        "result": result,
    }
    commit = db.commit_compute(payload, expected_rev=expected_rev)

    previous_plan = None
    if previous_snapshot and (previous_snapshot.get("result") or {}).get("status") == "ok":
        previous_plan = previous_snapshot["result"].get("plan")
    same_plan = (
        result.get("status") == "ok"
        and previous_plan is not None
        and previous_plan == result.get("plan")
    )
    confirm = {
        "same_plan": same_plan,
        "has_previous": previous_plan is not None,
        "previous_seq": (previous_snapshot or {}).get("seq"),
        "committed": commit["committed"],
        "stale_reason": commit.get("reason"),
        "snapshot_seq": commit.get("snapshot_seq"),
        "req_seq": req_seq,
        "data_rev": commit.get("data_rev", expected_rev),
    }

    html = render_template(
        "_plan_region.html",
        design=design,
        actual=actual,
        result=result,
        fresh_result=result,
        review=None,
        confirm=confirm,
        data_rev=commit.get("data_rev", expected_rev),
    )
    response = current_app.response_class(html, mimetype="text/html; charset=utf-8")
    response.headers["X-Plan-Seq-Echo"] = str(req_seq)
    response.headers["X-Plan-Data-Rev"] = str(confirm["data_rev"])
    response.headers["X-Plan-Commit"] = "committed" if commit["committed"] else "stale"
    response.headers["X-Plan-Snapshot-Seq"] = str(confirm["snapshot_seq"] or "")
    return response
