"""纸吊饰配重配平演示应用。"""
from __future__ import annotations

import os

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for

from . import db, plan_state
from .forms import parse_design_form
from .plan_api import bp as plan_api_bp
from .solver import solve


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-change-me"),
        DATABASE=os.path.join(app.instance_path, "mobile.sqlite"),
        PLAN_DEMO_HOOK=os.environ.get("PLAN_DEMO") == "1",
        PLAN_COMPUTE_DELAY_MS=int(os.environ.get("PLAN_COMPUTE_DELAY_MS", "0") or 0),
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    app.register_blueprint(plan_api_bp)

    @app.route("/")
    def index():
        return redirect(url_for("plan_view"))

    @app.route("/plan", methods=["GET"])
    def plan_view():
        design = db.load_design()
        actual = db.load_actual() or {}
        data_rev = db.load_data_rev()
        snapshot = db.load_plan_snapshot()

        # 打开安装单：先用当前设计与实挂复核“最近一次算出的最轻单”。
        review = plan_state.review_last_plan(snapshot, design, actual)

        # 同时按当前数据算一次权威结果：
        # - review=reuse 时页面主视图直接渲染复核通过的旧单（先显示）；
        # - review=calculating 时主视图收起旧单显示“正在计算”，权威结果仅放进
        #   <noscript> 兜底（无 JS / 测试客户端仍能看到最终结论），JS 到位后由
        #   /api/plan/fragment 异步片段替换。
        fresh = solve(design or {"rods": [], "weights": []}, actual)
        region_result = review["view"] if review["state"] == "reuse" else fresh

        return render_template(
            "plan.html",
            design=design,
            actual=actual,
            result=region_result,
            fresh_result=fresh,
            review=review,
            data_rev=data_rev,
            snapshot=snapshot,
        )

    @app.route("/design", methods=["GET", "POST"])
    def design_edit():
        design = db.load_design()
        if request.method == "POST":
            parsed, errors = parse_design_form(request.form)
            if errors:
                for msg in errors:
                    flash(msg, "error")
                return render_template("design.html", design=design, form_data=request.form)
            db.save_design(parsed)
            # 清理已删除杆的实挂记录；孔位变化导致的无效确认交给 solver 忽略并提示
            valid_ids = {r["id"] for r in parsed["rods"]}
            actual = {rid: rec for rid, rec in (db.load_actual() or {}).items()
                      if rid in valid_ids}
            db.save_actual(actual)
            # 挂法/库存已变：推进数据版本，旧安装单保留，等 /plan 打开时逐项复核。
            db.bump_data_rev()
            flash("吊饰设计已保存，打开安装单时将用当前设计与实挂复核旧单。", "ok")
            return redirect(url_for("plan_view"))
        return render_template("design.html", design=design, form_data=None)

    def _wants_json() -> bool:
        accept = request.headers.get("Accept", "")
        requested_with = request.headers.get("X-Requested-With", "")
        return ("application/json" in accept and "text/html" not in accept) \
            or requested_with.lower() == "xmlhttprequest" \
            or request.is_json \
            or request.path.startswith("/api/")

    @app.route("/actual/<rod_id>", methods=["POST"])
    def actual_register(rod_id):
        if request.is_json:
            data = request.get_json(silent=True) or {}
        else:
            data = request.form
        record, error, rev = plan_state.register_actual(rod_id, data)
        if error is not None:
            if _wants_json():
                return jsonify({"ok": False, "errors": [error], "data_rev": rev}), 400
            flash(error, "error")
            return redirect(url_for("plan_view"))
        message = f"杆“{rod_id}”的实挂挂法已登记，正在按新数据重新核对。"
        if _wants_json():
            return jsonify({"ok": True, "data_rev": rev,
                            "actual": {rod_id: record}, "message": message})
        flash("杆“{0}”的实挂挂法已登记并重新计算。".format(rod_id), "ok")
        return redirect(url_for("plan_view"))

    @app.route("/actual/<rod_id>/revoke", methods=["POST"])
    def actual_revoke(rod_id):
        existed, rev = plan_state.revoke_actual(rod_id)
        if _wants_json():
            return jsonify({
                "ok": True, "data_rev": rev, "revoked": existed,
                "message": (f"杆“{rod_id}”的确认已撤销，正在按新数据重新核对。"
                            if existed else f"杆“{rod_id}”没有已登记的确认。"),
            })
        if existed:
            flash(f"杆“{rod_id}”的确认已撤销，安装单已重新计算。", "ok")
        return redirect(url_for("plan_view"))

    @app.template_filter("signed")
    def signed(value):
        """带正负号的整数显示：0 显示为 0。"""
        try:
            v = int(value)
        except (TypeError, ValueError):
            return value
        return f"{v:+d}" if v != 0 else "0"

    return app
