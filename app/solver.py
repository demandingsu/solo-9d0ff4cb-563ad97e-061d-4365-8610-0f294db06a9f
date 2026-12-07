"""多层纸吊饰配重求解器。

数据结构（全部为普通 dict/list，可直接 JSON 序列化）：

design = {
    "rod_weight_default": int,   # 未单独填写杆重时使用，默认 0
    "weights": [                 # 两种砝码，顺序即 A/B 两型
        {"mass": int >= 1, "count": int >= 0},
        {"mass": int >= 1, "count": int >= 0},
    ],
    "rods": [
        {
            "id": str,
            "weight": int >= 0,                 # 杆自身重量（克），重心在支点，不产生力矩
            "ornaments": [{"pos": int 带正负号, "weight": int > 0}, ...],
            "holes":      [{"pos": int 带正负号}, ...],
            "hangers":    [{"pos": int 带正负号, "child_id": str}, ...],  # 至多 2 根
        }, ...  # 至多 32 根，形成一棵以挂点悬挂的树
    ],
}

actual = {rod_id: {"type": 0 | 1 | None, "hole_pos": int | None}}
    type=None / hole_pos=None 表示该杆确认“不加配重”。
    某杆出现在 actual 中即视为“已确认挂法”，求解时锁定该选择。

求解结果 result：
    正常：
    {"status": "ok", "plan": {rod_id: {"type": None/0/1, "hole_pos": None/int} ...},
     "used": {"a": int, "b": int}, "remaining": {"a": int, "b": int},
     "total_mass": int, "rod_mass": {rod_id: 每杆砝码重量（0 表示不加）},
     "subtree_weight": {rod_id: 该杆整串总重},
     "torque": {rod_id: {"left": int, "right": int}},
     "actual_usage": {"a": int, "b": int},
     "locked": [rod_id, ...]}
    无设计：{"status": "empty", ...}
    结构/数值错误：{"status": "design_error", "errors": [str, ...]}
    有设计但无法配平（含库存不足）：
    {"status": "infeasible", "reason": str,
     "actual_usage": {...}, "remaining": {...}, "locked": [...]}
"""
from __future__ import annotations

from typing import Any

MAX_RODS = 32
MAX_CHILDREN = 2
NONE_OPTION = {"type": None, "hole_pos": None}


def validate_design(design: Any) -> list[str]:
    """对设计做结构与取值校验，返回错误信息列表（空列表表示通过）。"""
    errors: list[str] = []
    if not isinstance(design, dict):
        return ["设计数据格式不正确。"]

    rods = design.get("rods")
    if not isinstance(rods, list):
        return ["缺少横杆数据。"]
    if len(rods) == 0:
        return []  # 空设计由上层单独处理
    if len(rods) > MAX_RODS:
        errors.append(f"横杆最多 {MAX_RODS} 根，当前有 {len(rods)} 根。")

    weights = design.get("weights")
    if not isinstance(weights, list) or len(weights) != 2:
        errors.append("需要两种砝码的配置。")
        weights = []
    for i, w in enumerate(weights):
        label = f"第 {i + 1} 种砝码"
        if not isinstance(w, dict):
            errors.append(f"{label}配置格式不正确。")
            continue
        mass = w.get("mass")
        count = w.get("count")
        if not isinstance(mass, int) or mass < 1:
            errors.append(f"{label}的单枚重量须为正整数（克）。")
        if not isinstance(count, int) or count < 0:
            errors.append(f"{label}的总枚数须为非负整数。")

    ids: list[str] = []
    id_set: set[str] = set()
    for rod in rods:
        if not isinstance(rod, dict):
            errors.append("存在格式不正确的横杆数据。")
            continue
        rid = rod.get("id")
        if not isinstance(rid, str) or not rid:
            errors.append("存在缺少编号的横杆。")
            continue
        if rid in id_set:
            errors.append(f"横杆编号“{rid}”重复。")
        id_set.add(rid)
        ids.append(rid)

        rw = rod.get("weight")
        if not isinstance(rw, int) or rw < 0:
            errors.append(f"杆“{rid}”的重量须为非负整数（克）。")

        for key, label, need_positive in (
            ("ornaments", "纸饰", True),
            ("holes", "配重孔", False),
            ("hangers", "挂点", False),
        ):
            items = rod.get(key)
            if not isinstance(items, list):
                errors.append(f"杆“{rid}”缺少{label}数据。")
                continue
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("pos"), int):
                    errors.append(f"杆“{rid}”存在未填写完整的{label}距离。")
                    continue
                if key == "ornaments":
                    ow = item.get("weight")
                    if not isinstance(ow, int) or ow <= 0:
                        errors.append(f"杆“{rid}”上的纸饰重量须为正整数（克）。")
            if key == "hangers" and len(items) > MAX_CHILDREN:
                errors.append(f"杆“{rid}”最多下挂 {MAX_CHILDREN} 根杆，当前有 {len(items)} 个挂点。")

    # 挂点引用与树形结构
    has_parent: set[str] = set()
    for rod in rods:
        if not isinstance(rod, dict) or not isinstance(rod.get("id"), str):
            continue
        rid = rod["id"]
        seen_children: set[str] = set()
        for h in rod.get("hangers", []) if isinstance(rod.get("hangers"), list) else []:
            if not isinstance(h, dict):
                continue
            cid = h.get("child_id")
            if cid is None or cid == "":
                continue
            if cid not in id_set:
                errors.append(f"杆“{rid}”的挂点引用了不存在的杆“{cid}”。")
                continue
            if cid == rid:
                errors.append(f"杆“{rid}”不能下挂自身。")
                continue
            if cid in seen_children:
                errors.append(f"杆“{rid}”重复下挂了杆“{cid}”。")
            seen_children.add(cid)
            if cid in has_parent:
                errors.append(f"杆“{cid}”被多根杆下挂，每根杆只能有一个上层支点。")
            has_parent.add(cid)

    if ids and not errors:
        roots = [r for r in ids if r not in has_parent]
        if len(roots) != 1:
            errors.append("挂法必须是一棵单根树：当前"
                          + ("找不到最顶层杆（存在循环）。" if not roots else
                             f"有 {len(roots)} 根没有上层支点的杆（{', '.join(roots)}）。"))
        else:
            # 从根出发做可达性检查，防环/防孤岛
            by_id = {r["id"]: r for r in rods if isinstance(r, dict) and isinstance(r.get("id"), str)}
            seen: set[str] = set()
            stack = [roots[0]]
            while stack:
                cur = stack.pop()
                if cur in seen:
                    errors.append("挂法中存在循环引用。")
                    break
                seen.add(cur)
                for h in by_id[cur].get("hangers", []):
                    cid = h.get("child_id")
                    if cid and cid in by_id:
                        stack.append(cid)
            if not errors and len(seen) != len(ids):
                errors.append("存在与顶层杆不连通的横杆（挂法不是一棵树）。")

    return errors


def _normalize_actual(actual: Any, rods_by_id: dict, holes_by_rod: dict) -> tuple[dict, list[str]]:
    """整理实挂确认数据，丢弃已不存在杆的记录；返回 (actual, 警告列表)。"""
    warnings: list[str] = []
    cleaned: dict[str, dict] = {}
    if not isinstance(actual, dict):
        return cleaned, warnings
    for rid, rec in actual.items():
        if rid not in rods_by_id:
            warnings.append(f"杆“{rid}”已从设计中删除，其实挂记录一并移除。")
            continue
        if not isinstance(rec, dict):
            continue
        ctype = rec.get("type")
        hole_pos = rec.get("hole_pos")
        if ctype is None:
            # 确认不加配重
            cleaned[rid] = {"type": None, "hole_pos": None}
            continue
        if ctype not in (0, 1):
            warnings.append(f"杆“{rid}”的实挂砝码类型无效，该确认已忽略。")
            continue
        valid_positions = {h["pos"] for h in holes_by_rod[rid]}
        if not isinstance(hole_pos, int) or hole_pos not in valid_positions:
            warnings.append(f"杆“{rid}”实挂的配重孔已不存在，该确认已忽略。")
            continue
        cleaned[rid] = {"type": ctype, "hole_pos": hole_pos}
    return cleaned, warnings


def solve(design: dict, actual: dict | None = None) -> dict:
    """核心求解：在满足逐杆力矩平衡与全局砝码库存的前提下，找配重总重最轻的方案。"""
    errors = validate_design(design)
    if errors:
        return {"status": "design_error", "errors": errors}

    rods = design.get("rods") or []
    if not rods:
        return {"status": "empty"}

    weights = design["weights"]
    cap_a = weights[0]["count"]
    cap_b = weights[1]["count"]
    mass_a = weights[0]["mass"]
    mass_b = weights[1]["mass"]

    rods_by_id = {r["id"]: r for r in rods}
    children_of: dict[str, list[str]] = {}
    parent_of: dict[str, str] = {}
    for rod in rods:
        kids = [h["child_id"] for h in rod.get("hangers", []) if h.get("child_id")]
        children_of[rod["id"]] = kids
        for kid in kids:
            parent_of[kid] = rod["id"]
    root = next(rid for rid in rods_by_id if rid not in parent_of)

    holes_by_rod = {r["id"]: list(r.get("holes", [])) for r in rods}
    actual, warnings = _normalize_actual(actual or {}, rods_by_id, holes_by_rod)
    locked_set = set(actual.keys())

    # 已确认（锁定）部分对全局库存的占用
    actual_usage = {"a": 0, "b": 0}
    for rid, rec in actual.items():
        if rec["type"] == 0:
            actual_usage["a"] += 1
        elif rec["type"] == 1:
            actual_usage["b"] += 1
    if actual_usage["a"] > cap_a or actual_usage["b"] > cap_b:
        return _infeasible(
            "已确认挂法占用的砝码已超过库存总数，请先撤销部分确认。",
            actual, actual_usage, weights, warnings)

    # 后序遍历（子先于父）
    order: list[str] = []
    stack = [root]
    while stack:
        cur = stack.pop()
        order.append(cur)
        stack.extend(children_of[cur])
    postorder = list(reversed(order))

    # 每个节点的 DP：
    # dp[rid] = {(na, nb): choice_dict}
    #   (na, nb) 为该子树内已锁定 + 待安排的 A/B 砝码总数
    #   choice_dict 记录本杆选项、各子杆沿用的状态，以及该状态下子树整串重量
    dp: dict[str, dict[tuple[int, int], dict]] = {}
    torque_info: dict[str, dict] = {}

    def rod_options(rid: str) -> list[dict]:
        """本杆允许的配重选项；已确认杆只有实挂那一个选项。"""
        if rid in actual:
            return [dict(actual[rid])]
        opts = [dict(NONE_OPTION)]
        for h in holes_by_rod[rid]:
            opts.append({"type": 0, "hole_pos": h["pos"]})
            opts.append({"type": 1, "hole_pos": h["pos"]})
        return opts

    def option_mass(opt: dict) -> int:
        if opt["type"] == 0:
            return mass_a
        if opt["type"] == 1:
            return mass_b
        return 0

    for rid in postorder:
        rod = rods_by_id[rid]
        kids = children_of[rid]

        base_weight = rod["weight"] + sum(o["weight"] for o in rod.get("ornaments", []))
        ornament_torque = sum(o["weight"] * o["pos"] for o in rod.get("ornaments", []))

        # 1) 子树状态组合（笛卡尔积 + 库存剪枝），同时累计各组合下的子串重量
        combos: list[dict] = [{"ka": 0, "kb": 0, "kids": {}, "kid_weight": 0,
                               "hanger_torque": 0}]
        for kid in kids:
            next_combos = []
            kid_states = dp[kid]
            hanger_pos = next(h["pos"] for h in rod["hangers"] if h.get("child_id") == kid)
            for base in combos:
                for (ka, kb), choice in kid_states.items():
                    na = base["ka"] + ka
                    nb = base["kb"] + kb
                    if na <= cap_a and nb <= cap_b:
                        next_combos.append({
                            "ka": na, "kb": nb,
                            "kids": {**base["kids"], kid: (ka, kb, choice)},
                            "kid_weight": base["kid_weight"] + choice["total_weight"],
                            "hanger_torque":
                                base["hanger_torque"] + choice["total_weight"] * hanger_pos,
                        })
            combos = next_combos
            if not combos:
                break

        # 2) 本杆固定力矩 = 纸饰力矩 + 各下挂整串（含其砝码）经挂点施加的力矩
        local_dp: dict[tuple[int, int], dict] = {}
        opts = rod_options(rid)
        any_balanced: dict | None = None
        for combo in combos:
            fixed_torque = ornament_torque + combo["hanger_torque"]
            for opt in opts:
                cw_torque = option_mass(opt) * (opt["hole_pos"] or 0)
                if fixed_torque + cw_torque != 0:  # 杆自重位于支点，力矩为 0
                    continue
                da, db = (1, 0) if opt["type"] == 0 else ((0, 1) if opt["type"] == 1 else (0, 0))
                key = (combo["ka"] + da, combo["kb"] + db)
                if key[0] > cap_a or key[1] > cap_b:
                    continue
                total_weight = base_weight + combo["kid_weight"] + option_mass(opt)
                if key not in local_dp:  # 同用量只保留一个确定性方案
                    local_dp[key] = {
                        "option": opt,
                        "kids": combo["kids"],
                        "total_weight": total_weight,
                    }
                    if any_balanced is None:
                        any_balanced = {"fixed": fixed_torque, "cw": cw_torque}
        dp[rid] = local_dp

        if any_balanced is not None:
            total_signed = any_balanced["fixed"] + any_balanced["cw"]
            torque_info[rid] = {
                "left": abs(min(total_signed, 0)),
                "right": abs(max(total_signed, 0)),
            }
        else:
            # 无可行状态时，退而展示不含砝码的固定力矩两侧值，供课堂分析
            sample = combos[0] if combos else {"hanger_torque": 0}
            fixed = ornament_torque + sample["hanger_torque"]
            torque_info[rid] = {"left": abs(min(fixed, 0)), "right": abs(max(fixed, 0))}

    root_states = dp[root]
    if not root_states:
        if locked_set:
            reason = "在保留已确认挂法的前提下，剩余砝码与孔位无法让全部横杆平衡。"
        else:
            reason = "现有孔位与砝码库存无法让所有横杆同时平衡，可增加配重孔或调整挂点。"
        return _infeasible(reason, actual, actual_usage, weights, warnings)

    # 3) 在根节点可行状态中选配重总重最轻；同重时少占枚数，再按 A/B 用量确定性取序
    def state_sort_key(item):
        (na, nb), _ = item
        return (na * mass_a + nb * mass_b, na + nb, na, nb)

    best_key, best_choice = min(root_states.items(), key=state_sort_key)

    # 4) 回溯出逐杆方案，并收集各子树在该方案下的整串重量
    plan: dict[str, dict] = {}
    subtree_weight: dict[str, int] = {}
    stack = [(root, best_choice)]
    while stack:
        rid, choice = stack.pop()
        plan[rid] = dict(choice["option"])
        subtree_weight[rid] = choice["total_weight"]
        for kid, (_ka, _kb, kid_choice) in choice["kids"].items():
            stack.append((kid, kid_choice))

    used_a, used_b = best_key
    rod_mass = {rid: option_mass(opt) for rid, opt in plan.items()}

    return {
        "status": "ok",
        "plan": plan,
        "used": {"a": used_a, "b": used_b},
        "remaining": {"a": cap_a - used_a, "b": cap_b - used_b},
        "total_mass": used_a * mass_a + used_b * mass_b,
        "rod_mass": rod_mass,
        "subtree_weight": subtree_weight,
        "torque": torque_info,
        "actual_usage": actual_usage,
        "locked": sorted(locked_set),
        "warnings": warnings,
        "weight_mass": {"a": mass_a, "b": mass_b},
    }


def _infeasible(reason, actual, actual_usage, weights, warnings):
    cap_a = weights[0]["count"]
    cap_b = weights[1]["count"]
    return {
        "status": "infeasible",
        "reason": reason,
        "actual_usage": actual_usage,
        "remaining": {"a": cap_a - actual_usage["a"], "b": cap_b - actual_usage["b"]},
        "locked": sorted(actual.keys()),
        "warnings": warnings,
        "weight_mass": {"a": weights[0]["mass"], "b": weights[1]["mass"]},
    }
