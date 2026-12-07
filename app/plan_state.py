"""安装单“旧单复核”与实挂提交解析。

打开 /plan 时，页面手里的“最近一次算出的最轻单”是 db 中持久化的
plan_snapshot。本模块用**当前设计 + 当前有效实挂**对旧单做一次独立复核
（不复用求解器的最优选择，而是直接校验旧单本身）：

1. 旧单与现有横杆逐根对应（编号集合完全一致，不多不少）；
2. 旧单每个选项在当前设计下仍是合法选项（型号存在、孔位仍在该杆上）；
3. 旧单总用量不超过当前砝码库存；
4. 旧单与**有效**实挂记录一致（失效/被清理的实挂由 solver 归一化忽略）；
5. 用旧单自己的选法自底向上重算整串重量并逐杆校验力矩为 0。

全部通过 → state="reuse"，页面先显示「可挂，最轻方案待确认」并继续后台重算；
任一不通过 → state="calculating"，收起旧单显示“正在计算”，等待权威新结果。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Mapping

from . import db
from .solver import _normalize_actual, validate_design


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().replace(microsecond=0).isoformat()


def fingerprint(obj: Any) -> str:
    """对设计/实挂做规范化哈希，便于在快照与日志中辨认数据版本。"""
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def format_option(opt: Any) -> str:
    if not isinstance(opt, dict):
        return repr(opt)
    if opt.get("type") is None:
        return "不加配重"
    return f"{'A' if opt.get('type') == 0 else 'B'}@ {opt.get('hole_pos')} mm"


def _is_real_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def verify_old_plan(plan: Any, design: dict, actual: dict | None) -> tuple[bool, list[str], dict | None]:
    """独立复核旧单。返回 (是否通过, 原因列表, 供模板渲染的 result 视图)。"""
    reasons: list[str] = []

    if not isinstance(plan, dict) or not plan:
        return False, ["历史安装单中没有逐杆方案，无法沿用。"], None

    design_errors = validate_design(design)
    if design_errors:
        return False, [f"当前设计结构或数值有误，旧单无法复核：{e}" for e in design_errors], None

    rods = design.get("rods") or []
    by_id = {r["id"]: r for r in rods}
    current_ids = [r["id"] for r in rods]
    weights = design["weights"]
    mass = {0: weights[0]["mass"], 1: weights[1]["mass"]}
    cap = {0: weights[0]["count"], 1: weights[1]["count"]}
    holes_by_rod: dict[str, list[dict]] = {r["id"]: list(r.get("holes", [])) for r in rods}
    hole_positions = {rid: {h["pos"] for h in holes} for rid, holes in holes_by_rod.items()}

    # 1) 逐根对应
    plan_ids = set(plan.keys())
    missing = [rid for rid in current_ids if rid not in plan]
    extra = [rid for rid in plan_ids if rid not in by_id]
    if missing:
        reasons.append("旧单缺少当前横杆：" + "、".join(f"杆「{rid}」" for rid in missing) + "，不能逐根对应。")
    if extra:
        reasons.append("旧单包含当前设计中已不存在的横杆：" + "、".join(f"杆「{rid}」" for rid in extra) + "。")
    if missing or extra:
        return False, reasons, None

    # 2) 选项/孔位/型号可用；3) 库存统计
    used = {0: 0, 1: 0}
    rod_mass: dict[str, int] = {}
    normalized_plan: dict[str, dict] = {}
    for rid in current_ids:
        opt = plan.get(rid)
        if not isinstance(opt, dict):
            reasons.append(f"杆「{rid}」的旧单条目格式不正确。")
            continue
        ctype = opt.get("type")
        hole_pos = opt.get("hole_pos")
        if ctype is None and hole_pos is None:
            normalized_plan[rid] = {"type": None, "hole_pos": None}
            rod_mass[rid] = 0
            continue
        if isinstance(ctype, bool) or ctype not in (0, 1):
            reasons.append(f"杆「{rid}」旧单使用了当前不存在的砝码型号（{ctype!r}）。")
            continue
        if not _is_real_int(hole_pos) or hole_pos not in hole_positions[rid]:
            reasons.append(
                f"杆「{rid}」旧单的配重孔 {hole_pos if hole_pos is not None else '—'} "
                "在当前杆上已不存在或不可用。")
            continue
        used[ctype] += 1
        rod_mass[rid] = mass[ctype]
        normalized_plan[rid] = {"type": ctype, "hole_pos": hole_pos}

    if used[0] > cap[0]:
        reasons.append(f"旧单 A 型砝码共需 {used[0]} 枚，超过当前库存 {cap[0]} 枚。")
    if used[1] > cap[1]:
        reasons.append(f"旧单 B 型砝码共需 {used[1]} 枚，超过当前库存 {cap[1]} 枚。")

    # 4) 与有效实挂一致（无效实挂会被归一化丢弃并产生警告）
    cleaned_actual, warnings = _normalize_actual(actual or {}, by_id, holes_by_rod)
    for rid, rec in cleaned_actual.items():
        old_opt = normalized_plan.get(rid) or plan.get(rid)
        if old_opt != rec:
            reasons.append(
                f"杆「{rid}」旧单与有效实挂不一致：旧单为“{format_option(old_opt)}”，"
                f"实挂为“{format_option(rec)}”。")

    if reasons:
        return False, reasons, None

    # 5) 用旧单选法重算整串重量与逐杆力矩（当前树形挂法）
    children_of: dict[str, list[str]] = {}
    parent_of: dict[str, str] = {}
    hanger_pos_by_kid: dict[tuple[str, str], int] = {}
    for rod in rods:
        kids = [h["child_id"] for h in rod.get("hangers", []) if h.get("child_id")]
        children_of[rod["id"]] = kids
        for h in rod.get("hangers", []):
            cid = h.get("child_id")
            if cid:
                parent_of[cid] = rod["id"]
                hanger_pos_by_kid[(rod["id"], cid)] = h["pos"]
    root = next(rid for rid in current_ids if rid not in parent_of)

    order: list[str] = []
    stack = [root]
    while stack:
        cur = stack.pop()
        order.append(cur)
        stack.extend(children_of[cur])
    postorder = list(reversed(order))

    subtree_weight: dict[str, int] = {}
    torque_view: dict[str, dict] = {}
    for rid in postorder:
        rod = by_id[rid]
        opt = normalized_plan[rid]
        ctype, hole_pos = opt["type"], opt["hole_pos"]
        own_weight = (rod.get("weight") or 0) + sum(o["weight"] for o in rod.get("ornaments", []))
        cw_mass = mass[ctype] if ctype is not None else 0
        cw_torque = cw_mass * (hole_pos or 0)
        total = own_weight + cw_mass
        torque = sum(o["weight"] * o["pos"] for o in rod.get("ornaments", []))
        for kid in children_of[rid]:
            kid_weight = subtree_weight[kid]
            total += kid_weight
            torque += kid_weight * hanger_pos_by_kid[(rid, kid)]
        torque += cw_torque
        subtree_weight[rid] = total
        if torque != 0:
            reasons.append(
                f"杆「{rid}」按当前设计与旧单选法复核，合力矩为 {torque:+d} 克·毫米，"
                "已不能配平（老师改动挂法/重量后旧单可能失效）。")
        torque_view[rid] = {"left": abs(min(torque, 0)), "right": abs(max(torque, 0))}

    if reasons:
        return False, reasons, None

    actual_usage = {"a": sum(1 for r in cleaned_actual.values() if r["type"] == 0),
                    "b": sum(1 for r in cleaned_actual.values() if r["type"] == 1)}
    view = {
        "status": "ok",
        "plan": normalized_plan,
        "used": {"a": used[0], "b": used[1]},
        "remaining": {"a": cap[0] - used[0], "b": cap[1] - used[1]},
        "total_mass": used[0] * mass[0] + used[1] * mass[1],
        "rod_mass": {rid: rod_mass.get(rid, 0) for rid in current_ids},
        "subtree_weight": subtree_weight,
        "torque": torque_view,
        "actual_usage": actual_usage,
        "locked": sorted(cleaned_actual.keys()),
        "warnings": warnings,
        "weight_mass": {"a": mass[0], "b": mass[1]},
        "plan_source": "snapshot",
    }
    return True, [], view


def review_last_plan(snapshot: dict | None, design: dict | None,
                     actual: dict | None) -> dict:
    """对持久化的最近一次最轻单做复核，返回页面渲染所需的 review 上下文。"""
    checked_at = now_iso()
    base = {"checked_at": checked_at, "snapshot_seq": None,
            "snapshot_created_at": None}
    if not design:
        return {**base, "state": "calculating", "view": None,
                "reasons": ["还没有吊饰设计，请先到设计录入页创建。"]}
    if not isinstance(snapshot, dict):
        return {**base, "state": "calculating", "view": None,
                "reasons": ["还没有最近一次算出的最轻单（首次打开或历史快照缺失），正在计算。"]}
    result = snapshot.get("result") or {}
    plan = result.get("plan") if result.get("status") == "ok" else None
    base["snapshot_seq"] = snapshot.get("seq")
    base["snapshot_created_at"] = snapshot.get("committed_at")
    if plan is None:
        return {**base, "state": "calculating", "view": None,
                "reasons": ["最近一次计算结论是无解或设计错误，没有可沿用的旧安装单，正在按当前数据重算。"]}

    ok, reasons, view = verify_old_plan(plan, design, actual or {})
    if ok:
        return {**base, "state": "reuse", "reasons": [], "view": view}
    return {**base, "state": "calculating", "reasons": reasons, "view": None}


def parse_actual_submission(design: dict | None, rod_id: str,
                             data: Mapping[str, Any]) -> tuple[dict | None, str | None]:
    """解析实挂登记提交（传统表单或 JSON 均可），返回 (记录, 错误信息)。"""
    design = design or {"rods": []}
    rod = next((r for r in design.get("rods", []) if r.get("id") == rod_id), None)
    if rod is None:
        return None, f"杆“{rod_id}”不存在。"

    choice = str(data.get("choice", "none") or "none")
    if choice == "none":
        return {"type": None, "hole_pos": None}, None

    raw_type = data.get("weight_type", "")
    raw_hole = data.get("hole_pos", "")
    try:
        wtype = int(raw_type)
        hole_pos = int(raw_hole)
    except (TypeError, ValueError):
        return None, "请选择有效的砝码类型和配重孔。"
    if isinstance(raw_type, bool) or wtype not in (0, 1):
        return None, "砝码类型无效。"
    if isinstance(raw_hole, bool):
        return None, "配重孔无效。"
    valid_holes = {h["pos"] for h in rod.get("holes", [])}
    if hole_pos not in valid_holes:
        return None, "所选配重孔不在该杆上。"
    return {"type": wtype, "hole_pos": hole_pos}, None


def register_actual(rod_id: str, data: Mapping[str, Any]) -> tuple[dict | None, str | None, int]:
    """落库一条实挂登记并推进数据版本。"""
    design = db.load_design() or {"rods": []}
    record, error = parse_actual_submission(design, rod_id, data)
    if error is not None:
        return None, error, db.load_data_rev()
    actual = db.load_actual() or {}
    actual[rod_id] = record
    db.save_actual(actual)
    rev = db.bump_data_rev()
    return record, None, rev


def revoke_actual(rod_id: str) -> tuple[bool, int]:
    """撤销一条实挂确认；返回 (是否确实存在并删除, 新版本号)。"""
    actual = db.load_actual() or {}
    existed = rod_id in actual
    if existed:
        del actual[rod_id]
        db.save_actual(actual)
        rev = db.bump_data_rev()
    else:
        rev = db.load_data_rev()
    return existed, rev
