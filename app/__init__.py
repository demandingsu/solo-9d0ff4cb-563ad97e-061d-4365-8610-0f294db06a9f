"""纸吊饰配重配平演示应用。"""
from __future__ import annotations

import os

from flask import Flask, flash, redirect, render_template, request, url_for

from . import db
from .forms import parse_design_form
from .solver import solve


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-change-me"),
        DATABASE=os.path.join(app.instance_path, "mobile.sqlite"),
    )
    if test_config:
        app.config.update(test_config)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)

    @app.route("/")
    def index():
        return redirect(url_for("plan_view"))

    @app.route("/plan", methods=["GET"])
    def plan_view():
        design = db.load_design()
        actual = db.load_actual() or {}
        result = solve(design or {"rods": [], "weights": []}, actual)
        return render_template("plan.html", result=result, design=design, actual=actual)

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
            flash("吊饰设计已保存，安装单已重新计算。", "ok")
            return redirect(url_for("plan_view"))
        return render_template("design.html", design=design, form_data=None)

    @app.route("/actual/<rod_id>", methods=["POST"])
    def actual_register(rod_id):
        design = db.load_design() or {"rods": []}
        rod_ids = {r["id"] for r in design.get("rods", [])}
        if rod_id not in rod_ids:
            flash(f"杆“{rod_id}”不存在。", "error")
            return redirect(url_for("plan_view"))

        actual = db.load_actual() or {}
        choice = request.form.get("choice", "none")
        if choice == "none":
            actual[rod_id] = {"type": None, "hole_pos": None}
        else:
            try:
                wtype = int(request.form.get("weight_type", ""))
                hole_pos = int(request.form.get("hole_pos", ""))
            except (TypeError, ValueError):
                flash("请选择有效的砝码类型和配重孔。", "error")
                return redirect(url_for("plan_view"))
            if wtype not in (0, 1):
                flash("砝码类型无效。", "error")
                return redirect(url_for("plan_view"))
            valid_holes = {h["pos"] for h in
                           next(r for r in design["rods"] if r["id"] == rod_id)["holes"]}
            if hole_pos not in valid_holes:
                flash("所选配重孔不在该杆上。", "error")
                return redirect(url_for("plan_view"))
            actual[rod_id] = {"type": wtype, "hole_pos": hole_pos}
        db.save_actual(actual)
        flash(f"杆“{rod_id}”的实挂挂法已登记并重新计算。", "ok")
        return redirect(url_for("plan_view"))

    @app.route("/actual/<rod_id>/revoke", methods=["POST"])
    def actual_revoke(rod_id):
        actual = db.load_actual() or {}
        if rod_id in actual:
            del actual[rod_id]
            db.save_actual(actual)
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
