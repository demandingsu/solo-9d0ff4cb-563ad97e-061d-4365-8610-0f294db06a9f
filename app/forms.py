"""把设计编辑页提交的 HTML 表单解析为 solver 使用的 design 结构。"""
from __future__ import annotations

from typing import Any

from .solver import MAX_CHILDREN, MAX_RODS


def _int_field(form, name: str, errors: list[str], label: str,
               allow_blank: bool = False, default: int | None = None) -> int | None:
    raw = form.get(name, "")
    if raw is None or str(raw).strip() == "":
        if allow_blank:
            return default
        errors.append(f"{label}不能为空。")
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        errors.append(f"{label}必须是整数，当前填写为“{raw}”。")
        return None


def _parse_rows(form, prefix: str, count: int, fields: tuple[str, ...],
                errors: list[str], labels: dict[str, str],
                signed: set[str] | None = None,
                str_fields: set[str] | None = None) -> list[dict]:
    """解析按 0..count-1 编号的重复行；整行全空则跳过，缺字段则报错。"""
    signed = signed or set()
    str_fields = str_fields or set()
    rows: list[dict] = []
    for i in range(count):
        values = {f: form.get(f"{prefix}-{i}-{f}", "").strip() for f in fields}
        if all(v == "" for v in values.values()):
            continue
        row: dict[str, Any] = {}
        ok = True
        for f in fields:
            label = labels.get(f, f)
            if values[f] == "":
                errors.append(f"{labels.get('_row', '一行数据')}第 {i + 1} 行缺少{label}。")
                ok = False
                continue
            if f in str_fields:
                row[f] = values[f]
                continue
            try:
                val = int(values[f])
            except ValueError:
                errors.append(f"{labels.get('_row', '一行数据')}第 {i + 1} 行的{label}须为整数。")
                ok = False
                continue
            row[f] = val
        if ok:
            rows.append(row)
    return rows


def parse_design_form(form) -> tuple[dict | None, list[str]]:
    errors: list[str] = []

    mass_a = _int_field(form, "weight_a_mass", errors, "第 1 种砝码单枚重量")
    count_a = _int_field(form, "weight_a_count", errors, "第 1 种砝码总枚数")
    mass_b = _int_field(form, "weight_b_mass", errors, "第 2 种砝码单枚重量")
    count_b = _int_field(form, "weight_b_count", errors, "第 2 种砝码总枚数")
    for label, mass, count in (
        ("第 1 种砝码", mass_a, count_a),
        ("第 2 种砝码", mass_b, count_b),
    ):
        if mass is not None and mass < 1:
            errors.append(f"{label}单枚重量须为正整数（克）。")
        if count is not None and count < 0:
            errors.append(f"{label}总枚数须为非负整数。")

    order_raw = form.get("rod_order", "")
    order = [x for x in order_raw.split(",") if x]
    if not order:
        errors.append("至少需要一根横杆。")
        return None, errors
    if len(order) > MAX_RODS:
        errors.append(f"横杆最多 {MAX_RODS} 根。")
        return None, errors

    rods: list[dict] = []
    used_ids: set[str] = set()
    for idx in order:
        prefix = f"rod-{idx}"
        rid = form.get(f"{prefix}-id", "").strip()
        if not rid:
            rid = f"杆{idx}"
        if rid in used_ids:
            errors.append(f"横杆编号“{rid}”重复，请修改。")
        used_ids.add(rid)

        weight = _int_field(form, f"{prefix}-weight", errors,
                            f"杆“{rid}”的重量", allow_blank=True, default=0)

        orn_rows = _parse_rows(
            form, f"{prefix}-orn", _int_count(form, prefix, "orn"),
            ("pos", "weight"), errors,
            {"_row": f"杆“{rid}”的纸饰", "pos": "距离（带正负号的毫米）", "weight": "重量（克）"},
            signed={"pos"})
        hole_rows = _parse_rows(
            form, f"{prefix}-hole", _int_count(form, prefix, "hole"),
            ("pos",), errors,
            {"_row": f"杆“{rid}”的配重孔", "pos": "孔位距离（带正负号的毫米）"},
            signed={"pos"})
        hanger_rows = _parse_rows(
            form, f"{prefix}-hanger", _int_count(form, prefix, "hanger"),
            ("pos", "child_id"), errors,
            {"_row": f"杆“{rid}”的挂点", "pos": "挂点距离（带正负号的毫米）",
             "child_id": "下挂杆编号"}, signed={"pos"}, str_fields={"child_id"})
        if len(hanger_rows) > MAX_CHILDREN:
            errors.append(f"杆“{rid}”最多下挂 {MAX_CHILDREN} 根杆。")
        if weight is not None and weight < 0:
            errors.append(f"杆“{rid}”的重量须为非负整数（克）。")
        for r in orn_rows:
            if r["weight"] <= 0:
                errors.append(f"杆“{rid}”上的纸饰重量须为正整数（克）。")
                break

        rods.append({
            "id": rid,
            "weight": weight if weight is not None else 0,
            "ornaments": [{"pos": r["pos"], "weight": r["weight"]} for r in orn_rows],
            "holes": [{"pos": r["pos"]} for r in hole_rows],
            "hangers": [{"pos": r["pos"], "child_id": r["child_id"]} for r in hanger_rows],
        })

    if errors:
        return None, errors

    design = {
        "weights": [
            {"mass": mass_a, "count": count_a},
            {"mass": mass_b, "count": count_b},
        ],
        "rods": rods,
    }
    return design, []


def _int_count(form, prefix: str, kind: str) -> int:
    raw = form.get(f"{prefix}-{kind}_count", "0")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0
