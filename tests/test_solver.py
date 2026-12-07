"""求解器核心逻辑测试（纯整数力矩，不依赖 Flask）。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.seed import seed_design
from app.solver import MAX_RODS, solve, validate_design


def leaf(rid, weight, ornaments, holes=None, hangers=None, rod_weight=0):
    return {
        "id": rid, "weight": rod_weight,
        "ornaments": ornaments,
        "holes": holes or [],
        "hangers": hangers or [],
    }


def design(rods, mass_a=10, count_a=10, mass_b=25, count_b=10):
    return {
        "weights": [
            {"mass": mass_a, "count": count_a},
            {"mass": mass_b, "count": count_b},
        ],
        "rods": rods,
    }


class SeedTests(unittest.TestCase):
    def test_seed_balances_with_single_a_weight(self):
        res = solve(seed_design())
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["used"], {"a": 1, "b": 0})
        self.assertEqual(res["total_mass"], 10)
        # 只有右叶杆 R 需要配重，位置 -50
        self.assertIsNone(res["plan"]["T"]["type"])
        self.assertIsNone(res["plan"]["L"]["type"])
        self.assertEqual(res["plan"]["R"], {"type": 0, "hole_pos": -50})
        # 整串重量
        self.assertEqual(res["subtree_weight"]["L"], 15)
        self.assertEqual(res["subtree_weight"]["R"], 30)
        self.assertEqual(res["subtree_weight"]["T"], 53)
        # 每杆力矩两侧相等
        for rid, t in res["torque"].items():
            self.assertEqual(t["left"], t["right"], f"杆 {rid} 未平衡")

    def test_naturally_balanced_rod_needs_no_counterweight(self):
        d = design([leaf("X", 0, [{"pos": -40, "weight": 5}, {"pos": 40, "weight": 5}],
                         holes=[{"pos": -60}, {"pos": 60}])])
        res = solve(d)
        self.assertEqual(res["status"], "ok")
        self.assertIsNone(res["plan"]["X"]["type"])
        self.assertEqual(res["total_mass"], 0)
        self.assertEqual(res["used"], {"a": 0, "b": 0})


class MinimizationTests(unittest.TestCase):
    def test_prefers_lighter_weight_when_both_balance(self):
        # 固定力矩 +100：A(10g)@-10 或 B(25g)@-4 都可平衡，应选更轻的 A，总重 10
        d = design([
            leaf("X", 0, [{"pos": 20, "weight": 5}],
                 holes=[{"pos": -10}, {"pos": -4}])
        ])
        res = solve(d)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["plan"]["X"], {"type": 0, "hole_pos": -10})
        self.assertEqual(res["total_mass"], 10)

    def test_zero_mass_option_wins_when_rod_balances_naturally(self):
        d = design([leaf("X", 0, [{"pos": 0, "weight": 3}], holes=[{"pos": -10}])])
        res = solve(d)
        self.assertEqual(res["status"], "ok")
        self.assertIsNone(res["plan"]["X"]["type"])

    def test_global_inventory_shared_and_enforced(self):
        # 两根叶杆各需一枚 A，但库存只有 1 枚 → 无解
        leaf_rods = [
            leaf("X", 0, [{"pos": 20, "weight": 5}], holes=[{"pos": -10}]),
            leaf("Y", 0, [{"pos": 20, "weight": 5}], holes=[{"pos": -10}]),
        ]
        parent = {
            "id": "P", "weight": 0, "ornaments": [], "holes": [],
            "hangers": [{"pos": -50, "child_id": "X"}, {"pos": 50, "child_id": "Y"}],
        }
        d = design([parent] + leaf_rods, count_a=1, count_b=0)
        res = solve(d)
        self.assertEqual(res["status"], "infeasible")
        # 库存足够即可解，共 2 枚 A（父杆两串等重等距，自身平衡）
        d2 = design([parent] + leaf_rods, count_a=2, count_b=0)
        res2 = solve(d2)
        self.assertEqual(res2["status"], "ok")
        self.assertEqual(res2["used"], {"a": 2, "b": 0})

    def test_upper_rod_counts_full_subtree_weight(self):
        # 叶杆 L：5g@-40 + 5g@40 平衡，整串重 10；父杆把 L 挂在 +50，
        # 产生 +500 力矩，需 A(10g)@-50 抵消。
        rods = [
            {
                "id": "P", "weight": 0, "ornaments": [],
                "holes": [{"pos": -50}],
                "hangers": [{"pos": 50, "child_id": "L"}],
            },
            leaf("L", 0, [{"pos": -40, "weight": 5}, {"pos": 40, "weight": 5}]),
        ]
        res = solve(design(rods))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["plan"]["P"], {"type": 0, "hole_pos": -50})
        self.assertIsNone(res["plan"]["L"]["type"])
        self.assertEqual(res["subtree_weight"]["L"], 10)

    def test_two_level_tree_dp_combines_subtree_states(self):
        # 两个子杆各需 1 枚 A，父杆自身天然平衡
        child = [{"pos": 20, "weight": 5}]
        rods = [
            {
                "id": "P", "weight": 0, "ornaments": [],
                "holes": [{"pos": -10}],
                "hangers": [
                    {"pos": -30, "child_id": "L"},
                    {"pos": 30, "child_id": "R"},
                ],
            },
            leaf("L", 0, child, holes=[{"pos": -10}]),
            leaf("R", 0, child, holes=[{"pos": -10}]),
        ]
        res = solve(design(rods, count_a=5))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["used"]["a"], 2)
        self.assertIsNone(res["plan"]["P"]["type"])
        # 父杆挂点等距等重，力矩平衡
        self.assertEqual(res["torque"]["P"]["left"], res["torque"]["P"]["right"])

    def test_global_lightest_mixed_selection_across_tree(self):
        # 4 叶杆各需抵消 +200 力矩：A(10g)@-20 或 B(25g)@-8 均可；
        # 中间杆/顶杆挂点距离为 0，不传递力矩，只负责把 4 叶连成合规的树。
        def leaf4(rid):
            return leaf(rid, 0, [{"pos": 40, "weight": 5}],
                        holes=[{"pos": -20}, {"pos": -8}])

        def mid(rid, a, b):
            return {"id": rid, "weight": 0, "ornaments": [], "holes": [],
                    "hangers": [{"pos": 0, "child_id": a}, {"pos": 0, "child_id": b}]}

        rods = [
            {"id": "T", "weight": 0, "ornaments": [], "holes": [],
             "hangers": [{"pos": 0, "child_id": "L"}, {"pos": 0, "child_id": "R"}]},
            mid("L", "L1", "L2"), mid("R", "R1", "R2"),
            leaf4("L1"), leaf4("L2"), leaf4("R1"), leaf4("R2"),
        ]
        # A 库存 3：3A+1B=55g 为最轻
        d = design(rods, count_a=3, count_b=4)
        res = solve(d)
        self.assertEqual(res["used"], {"a": 3, "b": 1})
        self.assertEqual(res["total_mass"], 55)
        # A 充足时全部选 A，总重 40g
        d2 = design(rods, count_a=4, count_b=4)
        res2 = solve(d2)
        self.assertEqual(res2["used"], {"a": 4, "b": 0})
        self.assertEqual(res2["total_mass"], 40)
        # 枚数总数不足 → 无解
        d3 = design(rods, count_a=1, count_b=1)
        self.assertEqual(solve(d3)["status"], "infeasible")
        # 独立复核 d2 每杆力矩均为 0
        massm = {0: 10, 1: 25, None: 0}
        by = {r["id"]: r for r in rods}
        sub: dict = {}

        def weight(rid):
            if rid in sub:
                return sub[rid]
            r = by[rid]
            v = r["weight"] + sum(o["weight"] for o in r["ornaments"])
            for h in r["hangers"]:
                v += weight(h["child_id"])
            v += massm[res2["plan"][rid]["type"]]
            sub[rid] = v
            return v

        for rid in by:
            weight(rid)
        for rid, r in by.items():
            torque = sum(o["weight"] * o["pos"] for o in r["ornaments"])
            torque += sum(sub[h["child_id"]] * h["pos"] for h in r["hangers"])
            opt = res2["plan"][rid]
            if opt["type"] is not None:
                torque += massm[opt["type"]] * opt["hole_pos"]
            self.assertEqual(torque, 0, f"杆 {rid} 力矩不为 0")


class ActualLockTests(unittest.TestCase):
    def setUp(self):
        self.d = design([
            leaf("X", 0, [{"pos": 20, "weight": 5}], holes=[{"pos": -10}, {"pos": -20}])
        ])

    def test_locked_actual_is_kept_even_if_different_from_optimal(self):
        # 最优是 A@-10（10g）；实挂登记 A@-20 不平衡 → 该锁定下无解
        res = solve(self.d, {"X": {"type": 0, "hole_pos": -20}})
        self.assertEqual(res["status"], "infeasible")
        self.assertEqual(res["locked"], ["X"])
        # 实挂记录仍然返回保留
        self.assertEqual(res["actual_usage"], {"a": 1, "b": 0})

    def test_locked_none_choice_forces_no_counterweight(self):
        res = solve(self.d, {"X": {"type": None, "hole_pos": None}})
        self.assertEqual(res["status"], "infeasible")

    def test_confirm_none_on_balanced_rod_ok(self):
        d = design([leaf("X", 0, [{"pos": 0, "weight": 1}], holes=[{"pos": -10}])])
        res = solve(d, {"X": {"type": None, "hole_pos": None}})
        self.assertEqual(res["status"], "ok")
        self.assertIsNone(res["plan"]["X"]["type"])

    def test_recalc_deducts_confirmed_usage_from_remaining(self):
        leaf_rods = [
            leaf("X", 0, [{"pos": 20, "weight": 5}], holes=[{"pos": -10}]),
            leaf("Y", 0, [{"pos": 20, "weight": 5}], holes=[{"pos": -10}]),
        ]
        parent = {
            "id": "P", "weight": 0, "ornaments": [], "holes": [],
            "hangers": [{"pos": -50, "child_id": "X"}, {"pos": 50, "child_id": "Y"}],
        }
        d = design([parent] + leaf_rods, count_a=3, count_b=0)
        res = solve(d, {"X": {"type": 0, "hole_pos": -10}})
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["used"]["a"], 2)
        self.assertEqual(res["remaining"]["a"], 1)
        self.assertEqual(res["actual_usage"]["a"], 1)

    def test_revoke_returns_to_optimal(self):
        # 同一求解：不带 actual 时应回到最优 A@-10
        res = solve(self.d)
        self.assertEqual(res["plan"]["X"], {"type": 0, "hole_pos": -10})

    def test_stale_actual_for_removed_rod_is_dropped_with_warning(self):
        res = solve(self.d, {"GONE": {"type": 0, "hole_pos": -10}})
        self.assertEqual(res["status"], "ok")
        self.assertNotIn("GONE", res["locked"])
        self.assertTrue(any("GONE" in w for w in res["warnings"]))

    def test_stale_hole_position_ignored_with_warning(self):
        res = solve(self.d, {"X": {"type": 0, "hole_pos": -999}})
        self.assertEqual(res["status"], "ok")  # 无效确认被忽略，按无确认求最优
        self.assertEqual(res["plan"]["X"], {"type": 0, "hole_pos": -10})
        self.assertTrue(any("X" in w for w in res["warnings"]))

    def test_inventory_overrun_by_actual_is_infeasible(self):
        res = solve(self.d, {"X": {"type": 0, "hole_pos": -10}})
        d = dict(self.d)
        d["weights"] = [{"mass": 10, "count": 0}, {"mass": 25, "count": 10}]
        res2 = solve(d, {"X": {"type": 0, "hole_pos": -10}})
        self.assertEqual(res2["status"], "infeasible")
        self.assertIn("库存", res2["reason"])


class ValidationTests(unittest.TestCase):
    def test_empty_design(self):
        self.assertEqual(solve({"rods": [], "weights": []})["status"], "empty")

    def test_duplicate_rod_id(self):
        d = design([
            leaf("X", 0, []),
            leaf("X", 0, []),
        ])
        errors = validate_design(d)
        self.assertTrue(any("重复" in e for e in errors))

    def test_more_than_two_children_rejected(self):
        d = design([
            {"id": "P", "weight": 0, "ornaments": [], "holes": [],
             "hangers": [{"pos": 1, "child_id": "A"}, {"pos": 2, "child_id": "B"},
                         {"pos": 3, "child_id": "C"}]},
            leaf("A", 0, []), leaf("B", 0, []), leaf("C", 0, []),
        ])
        errors = validate_design(d)
        self.assertTrue(any("最多下挂" in e for e in errors))

    def test_multiple_roots_rejected(self):
        d = design([leaf("A", 0, []), leaf("B", 0, [])])
        errors = validate_design(d)
        self.assertTrue(any("单根树" in e or "顶层" in e for e in errors))

    def test_cycle_rejected(self):
        d = design([
            {"id": "A", "weight": 0, "ornaments": [], "holes": [],
             "hangers": [{"pos": 1, "child_id": "B"}]},
            {"id": "B", "weight": 0, "ornaments": [], "holes": [],
             "hangers": [{"pos": 1, "child_id": "A"}]},
        ])
        errors = validate_design(d)
        self.assertTrue(errors)

    def test_dangling_child_reference(self):
        d = design([
            {"id": "A", "weight": 0, "ornaments": [], "holes": [],
             "hangers": [{"pos": 1, "child_id": "Z"}]},
        ])
        errors = validate_design(d)
        self.assertTrue(any("不存在" in e for e in errors))

    def test_bad_numbers(self):
        d = design([leaf("A", 0, [{"pos": 1.5, "weight": 2}])])
        errors = validate_design(d)
        self.assertTrue(errors)
        d2 = design([leaf("A", 0, [{"pos": 1, "weight": -2}])])
        self.assertTrue(validate_design(d2))

    def test_weight_config_validation(self):
        d = design([leaf("A", 0, [])], mass_a=0)
        errors = validate_design(d)
        self.assertTrue(any("单枚重量" in e for e in errors))

    def test_max_32_rods_accepted_33_rejected(self):
        rods = [leaf(f"R{i}", 0, []) for i in range(MAX_RODS)]
        # 32 根连成链
        for i in range(MAX_RODS - 1):
            rods[i]["hangers"] = [{"pos": 10, "child_id": f"R{i + 1}"}]
        d = design(rods, count_a=0, count_b=0)
        self.assertEqual(validate_design(d), [])
        rods.append(leaf("RX", 0, []))
        errors = validate_design(design(rods, count_a=0, count_b=0))
        self.assertTrue(any("最多" in e for e in errors))


class SignedDistanceTests(unittest.TestCase):
    def test_negative_and_positive_signed_positions(self):
        # 负侧纸饰产生负力矩，需正侧砝码平衡
        d = design([
            leaf("X", 0, [{"pos": -20, "weight": 5}], holes=[{"pos": 10}])
        ])
        res = solve(d)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["plan"]["X"], {"type": 0, "hole_pos": 10})

    def test_zero_distance_ornament_no_torque(self):
        d = design([leaf("X", 0, [{"pos": 0, "weight": 9}], holes=[{"pos": 10}])])
        res = solve(d)
        self.assertIsNone(res["plan"]["X"]["type"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
