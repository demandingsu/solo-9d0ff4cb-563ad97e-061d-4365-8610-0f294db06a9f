"""旧单复核（沿用/撤下）、异步片段协议与“旧结果迟到”竞态守卫测试。

覆盖任务要求的三个自测场景：
- 旧单沿用：当前设计/实挂下复核通过 → /plan 首屏显示「可挂，最轻方案待确认」；
- 撤下：设计（挂法/库存/孔位/重量）或有效实挂变化导致复核失败 → 收起旧单、
  显示“正在计算”，并只接受当前数据的权威结论（无解时保留实挂）；
- 登记后旧结果迟到：带版本守卫的提交 + 单调 seq 协议，过期计算不落库、不覆盖。
另外通过子进程运行 tests/js/test_plan_guard.cjs 验证前端序号守卫。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app import db as db_mod
from app import plan_api
from app.plan_state import review_last_plan, verify_old_plan
from app.seed import seed_design
from app.solver import solve

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def seed_form_data(overrides: dict | None = None):
    """构造种子设计对应的 /design 表单数据（可覆盖顶层字段）。"""
    d = seed_design()
    data = {
        "weight_a_mass": str(d["weights"][0]["mass"]),
        "weight_a_count": str(d["weights"][0]["count"]),
        "weight_b_mass": str(d["weights"][1]["mass"]),
        "weight_b_count": str(d["weights"][1]["count"]),
    }
    order = []
    for i, rod in enumerate(d["rods"]):
        p = f"rod-{i}"
        order.append(str(i))
        data[f"{p}-id"] = rod["id"]
        data[f"{p}-weight"] = str(rod["weight"])
        data[f"{p}-orn_count"] = str(len(rod["ornaments"]))
        for j, o in enumerate(rod["ornaments"]):
            data[f"{p}-orn-{j}-pos"] = str(o["pos"])
            data[f"{p}-orn-{j}-weight"] = str(o["weight"])
        data[f"{p}-hole_count"] = str(len(rod["holes"]))
        for j, h in enumerate(rod["holes"]):
            data[f"{p}-hole-{j}-pos"] = str(h["pos"])
        data[f"{p}-hanger_count"] = str(len(rod["hangers"]))
        for j, h in enumerate(rod["hangers"]):
            data[f"{p}-hanger-{j}-pos"] = str(h["pos"])
            data[f"{p}-hanger-{j}-child_id"] = h["child_id"]
    data["rod_order"] = ",".join(order)
    if overrides:
        data.update(overrides)
    return data


def seed_snapshot(seq: int = 1) -> dict:
    res = solve(seed_design())
    assert res["status"] == "ok"
    return {
        "schema": 1, "seq": seq, "committed_at": "2026-12-07T00:00:00+08:00",
        "data_rev": 1, "design_fingerprint": "seed", "actual_fingerprint": "empty",
        "result": res,
    }


def design_without_r() -> dict:
    """删除 R 杆及其在 T 上的挂点后的两杆设计（T-L 仍平衡）。"""
    d = seed_design()
    d["rods"] = [r for r in d["rods"] if r["id"] != "R"]
    t = next(r for r in d["rods"] if r["id"] == "T")
    t["hangers"] = [h for h in t["hangers"] if h["child_id"] != "R"]
    return d


class OldPlanReviewPureTests(unittest.TestCase):
    def test_seed_old_plan_passes_all_checks(self):
        snap = seed_snapshot()
        ok, reasons, view = verify_old_plan(snap["result"]["plan"], seed_design(), {})
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])
        self.assertEqual(view["status"], "ok")
        self.assertEqual(view["plan"]["R"], {"type": 0, "hole_pos": -50})
        self.assertEqual(view["total_mass"], 10)
        # 复核视图自带逐杆整串重量与力矩
        self.assertEqual(view["subtree_weight"]["R"], 30)
        self.assertEqual(view["subtree_weight"]["T"], 53)

    def test_review_last_plan_returns_reuse(self):
        review = review_last_plan(seed_snapshot(), seed_design(), {})
        self.assertEqual(review["state"], "reuse")
        self.assertIsNotNone(review["view"])
        self.assertEqual(review["reasons"], [])

    def test_missing_snapshot_is_calculating(self):
        review = review_last_plan(None, seed_design(), {})
        self.assertEqual(review["state"], "calculating")
        self.assertIsNone(review["view"])
        self.assertTrue(any("最近一次" in r for r in review["reasons"]))

    def test_infeasible_last_conclusion_has_no_plan(self):
        snap = seed_snapshot()
        snap["result"] = {"status": "infeasible", "reason": "x"}
        review = review_last_plan(snap, seed_design(), {})
        self.assertEqual(review["state"], "calculating")
        self.assertTrue(any("无解" in r for r in review["reasons"]))

    def test_extra_rod_in_old_plan_fails_correspondence(self):
        # 当前设计已删除 R，旧单里仍有 R → 无法逐根对应
        snap = seed_snapshot()
        ok, reasons, _ = verify_old_plan(snap["result"]["plan"], design_without_r(), {})
        self.assertFalse(ok)
        self.assertTrue(any("已不存在的横杆" in r and "R" in r for r in reasons), reasons)

    def test_missing_rod_in_old_plan_fails_correspondence(self):
        plan = dict(seed_snapshot()["result"]["plan"])
        del plan["R"]
        ok, reasons, _ = verify_old_plan(plan, seed_design(), {})
        self.assertFalse(ok)
        self.assertTrue(any("缺少当前横杆" in r and "R" in r for r in reasons), reasons)

    def test_removed_hole_makes_old_option_unavailable(self):
        d = seed_design()
        r = next(x for x in d["rods"] if x["id"] == "R")
        r["holes"] = [{"pos": 50}]  # -50 孔被老师删掉
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], d, {})
        self.assertFalse(ok)
        self.assertTrue(any("配重孔" in r and "-50" in r for r in reasons), reasons)

    def test_inventory_cut_below_old_usage_fails(self):
        d = seed_design()
        d["weights"][0]["count"] = 0  # A 库存清空，旧单仍需 1 枚 A
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], d, {})
        self.assertFalse(ok)
        self.assertTrue(any("库存" in r and "A" in r for r in reasons), reasons)

    def test_weight_mass_change_breaks_torque(self):
        d = seed_design()
        d["weights"][0]["mass"] = 12  # A 单枚重量 10→12：R 的 -50 孔力矩改变
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], d, {})
        self.assertFalse(ok)
        self.assertTrue(any("力矩" in r and "R" in r for r in reasons), reasons)

    def test_hanger_position_change_breaks_upper_balance(self):
        d = seed_design()
        t = next(x for x in d["rods"] if x["id"] == "T")
        h = next(h for h in t["hangers"] if h["child_id"] == "R")
        h["pos"] = 41  # 挂点 40→41，R 整串 30g → 顶杆力矩不再抵消
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], d, {})
        self.assertFalse(ok)
        self.assertTrue(any("T" in r and "力矩" in r for r in reasons), reasons)

    def test_tampered_plan_that_does_not_balance_is_caught(self):
        plan = dict(seed_snapshot()["result"]["plan"])
        plan["R"] = {"type": 0, "hole_pos": 50}  # 孔存在但力矩反向，旧单本身不平
        ok, reasons, _ = verify_old_plan(plan, seed_design(), {})
        self.assertFalse(ok)
        self.assertTrue(any("不能配平" in r for r in reasons), reasons)

    def test_actual_different_from_old_plan_fails_consistency(self):
        actual = {"R": {"type": 1, "hole_pos": -50}}  # 有效 B@-50，与旧单 A@-50 不同
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], seed_design(), actual)
        self.assertFalse(ok)
        self.assertTrue(any("与有效实挂不一致" in r and "R" in r for r in reasons), reasons)

    def test_actual_confirm_none_conflicts_with_old_plan(self):
        actual = {"R": {"type": None, "hole_pos": None}}
        ok, reasons, _ = verify_old_plan(seed_snapshot()["result"]["plan"], seed_design(), actual)
        self.assertFalse(ok)
        self.assertTrue(any("不一致" in r for r in reasons), reasons)

    def test_matching_valid_actual_still_reuses(self):
        actual = {"R": {"type": 0, "hole_pos": -50}}
        ok, reasons, view = verify_old_plan(seed_snapshot()["result"]["plan"], seed_design(), actual)
        self.assertTrue(ok, reasons)
        self.assertEqual(view["locked"], ["R"])
        self.assertEqual(view["actual_usage"], {"a": 1, "b": 0})

    def test_stale_invalid_actual_is_ignored_not_fatal(self):
        actual = {"R": {"type": 0, "hole_pos": 999}}  # 孔已不存在 → 无效实挂
        ok, reasons, view = verify_old_plan(seed_snapshot()["result"]["plan"], seed_design(), actual)
        self.assertTrue(ok, reasons)
        self.assertTrue(any("R" in w for w in view["warnings"]))
        self.assertEqual(view["locked"], [])


class PlanFlowRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": os.path.join(self.tmp.name, "test.sqlite"),
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def db_call(self, fn):
        """在应用上下文里直接读取 SQLite（测试断言用）。"""
        with self.app.app_context():
            return fn()

    def _fragment(self, seq=1):
        return self.client.get(f"/api/plan/fragment?seq={seq}")

    def test_first_open_shows_calculating_but_noscript_has_solution(self):
        resp = self.client.get("/plan")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("正在计算", body)
        self.assertIn('data-review-state="calculating"', body)
        self.assertNotIn("可挂，最轻方案待确认", body)
        self.assertIn("plan.js", body)
        # 无 JS 兜底 / 测试客户端仍能看到当前数据的权威结论
        self.assertIn("配重安装单", body)
        self.assertIn("杆「R」", body)
        self.assertIn("-50", body)

    def test_fragment_persists_snapshot_then_reopen_reuses(self):
        resp = self._fragment(1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["X-Plan-Commit"], "committed")
        self.assertEqual(resp.headers["X-Plan-Seq-Echo"], "1")
        self.assertIn("配重安装单", resp.get_data(as_text=True))

        state = self.client.get("/api/plan/state").get_json()
        self.assertEqual(state["review"]["state"], "reuse")
        self.assertEqual(state["snapshot_seq"], 1)

        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("可挂，最轻方案待确认", body)
        self.assertIn("旧单复核通过", body)
        self.assertIn("杆「R」", body)
        self.assertIn("-50", body)

        # 页面打开后 JS 自动发起的第二轮权威计算：与旧单一致 → 确认条
        resp2 = self._fragment(2)
        self.assertEqual(resp2.headers["X-Plan-Commit"], "committed")
        self.assertIn("仍是配重总量最轻方案", resp2.get_data(as_text=True))

    def test_teacher_cuts_inventory_old_sheet_withdrawn_then_restored_reuses(self):
        self._fragment(1)  # 手里有种子最轻单 #1

        # 老师把 A 库存改成 0（改库存），并触发一次异步计算（无解，不覆盖 ok 快照）
        resp = self.client.post("/design", data=seed_form_data({"weight_a_count": "0"}))
        self.assertEqual(resp.status_code, 302)
        frag = self._fragment(2)
        self.assertEqual(frag.headers["X-Plan-Commit"], "committed")
        self.assertIn("当前条件下无解", frag.get_data(as_text=True))
        # 无解结论只写 conclusion，最近最轻单快照仍是 #1
        snap = self.db_call(db_mod.load_plan_snapshot)
        self.assertEqual(snap["seq"], 1)
        self.assertEqual(snap["result"]["status"], "ok")

        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("正在计算", body)
        self.assertIn("库存", body)  # 复核原因
        self.assertIn("当前条件下无解", body)  # noscript 权威结论

        # 老师把库存改回 4 → 旧单再次全部通过 → 沿用
        self.client.post("/design", data=seed_form_data({"weight_a_count": "4"}))
        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("可挂，最轻方案待确认", body)
        state = self.client.get("/api/plan/state").get_json()
        self.assertEqual(state["review"]["state"], "reuse")

    def test_teacher_changes_design_hole_old_sheet_withdrawn(self):
        self._fragment(1)
        data = seed_form_data()
        # 种子杆顺序为 T(0)、L(1)、R(2)；R 的第一个孔在 -50，老师把它改成 -49
        data["rod-2-hole-0-pos"] = "-49"
        self.client.post("/design", data=data)
        state = self.client.get("/api/plan/state").get_json()
        self.assertEqual(state["review"]["state"], "calculating")
        self.assertTrue(any("配重孔" in r for r in state["review"]["reasons"]))
        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("正在计算", body)
        self.assertIn("-50", body)  # 复核原因中保留旧孔位，便于学生看到为何失效

    def test_register_conflicting_actual_with_json_then_revoke_restores(self):
        self._fragment(1)
        resp = self.client.post("/actual/R", json={"choice": "none"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["ok"])
        # 实挂照实保留
        actual_saved = self.db_call(db_mod.load_actual)
        self.assertEqual(actual_saved["R"], {"type": None, "hole_pos": None})

        state = self.client.get("/api/plan/state").get_json()
        self.assertEqual(state["review"]["state"], "calculating")
        self.assertTrue(any("不一致" in r for r in state["review"]["reasons"]))

        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("正在计算", body)
        self.assertIn("与有效实挂不一致", body)
        self.assertIn("当前条件下无解", body)   # noscript 权威无解结论
        self.assertIn("已确认：", body)        # 实挂记录保留并展示
        self.assertIn("撤销确认", body)        # 等待区也可撤销

        resp = self.client.post("/actual/R/revoke", headers={"Accept": "application/json"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["ok"])
        self.assertNotIn("R", self.db_call(db_mod.load_actual))

        body = self.client.get("/plan").get_data(as_text=True)
        self.assertIn("可挂，最轻方案待确认", body)

    def test_ajax_invalid_hole_returns_400_and_does_not_bump_rev(self):
        rev_before = self.db_call(db_mod.load_data_rev)
        resp = self.client.post(
            "/actual/R",
            data={"choice": "weight", "weight_type": "0", "hole_pos": "999"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("配重孔不在该杆上", resp.get_json()["errors"][0])
        self.assertEqual(self.db_call(db_mod.load_data_rev), rev_before)

    def test_classic_form_post_still_redirects(self):
        resp = self.client.post("/actual/R", data={"choice": "none"}, follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/plan", resp.headers["Location"])

    def test_stale_compute_after_registration_is_rejected_by_rev_guard(self):
        """确定性竞态：A 轮计算基于 rev=1 且在 solve 内被屏障卡住；
        主线程登记实挂把数据推进到 rev=2；B 轮基于 rev=2 正常提交；
        放行 A 后，A 的提交因版本过期被拒绝（X-Plan-Commit: stale），
        快照仍为登记前的种子最轻单，结论为 B 的无解结果。"""
        self._fragment(1)  # 基线快照 seq=1 @ rev=1

        real_solve = plan_api.solve
        entered = threading.Event()
        release = threading.Event()
        call_count = {"n": 0}

        def blocked_solve(design, actual=None):
            call_count["n"] += 1
            if call_count["n"] == 1:
                entered.set()
                release.wait(timeout=10)
            return real_solve(design, actual)

        plan_api.solve = blocked_solve
        a_result: dict = {}

        def call_a():
            client_a = self.app.test_client()
            r = client_a.get("/api/plan/fragment?seq=1")
            a_result["status"] = r.status_code
            a_result["commit"] = r.headers.get("X-Plan-Commit")
            a_result["echo"] = r.headers.get("X-Plan-Seq-Echo")
            a_result["body"] = r.get_data(as_text=True)

        thread_a = threading.Thread(target=call_a, name="stale-compute-a")
        thread_a.start()
        try:
            self.assertTrue(entered.wait(timeout=10), "A 轮计算未进入 solve")

            # A 还在算旧数据时，学生登记 R=不加配重 → rev 1→2
            reg = self.client.post("/actual/R", data={"choice": "none"},
                                   headers={"Accept": "application/json"})
            self.assertEqual(reg.status_code, 200)
            self.assertEqual(self.db_call(db_mod.load_data_rev), 2)

            # 提交后按新数据发起 B 轮（patch 只阻塞第 1 次调用）
            rb = self._fragment(2)
            self.assertEqual(rb.headers["X-Plan-Commit"], "committed")
            self.assertIn("当前条件下无解", rb.get_data(as_text=True))

            # 放行迟到的 A
            release.set()
            thread_a.join(timeout=10)
            self.assertFalse(thread_a.is_alive(), "A 线程未结束")
        finally:
            release.set()
            thread_a.join(timeout=10)
            plan_api.solve = real_solve

        self.assertEqual(a_result.get("status"), 200)
        self.assertEqual(a_result.get("echo"), "1")  # seq 原样回显，供前端守卫识别
        self.assertEqual(a_result.get("commit"), "stale")  # 后端版本守卫拒绝落库

        # 最近最轻单快照没有被 A 的旧结果覆盖，也没有被 B 的无解结论覆盖
        with self.app.app_context():
            snap = db_mod.load_plan_snapshot()
            conclusion = db_mod.load_plan_conclusion()
        self.assertEqual(snap["seq"], 1)
        self.assertEqual(snap["result"]["status"], "ok")
        self.assertEqual(snap["result"]["plan"]["R"], {"type": 0, "hole_pos": -50})
        # 最新结论是 B 轮基于 rev=2 的无解
        self.assertEqual(conclusion["status"], "infeasible")
        self.assertEqual(conclusion["data_rev"], 2)
        self.assertEqual(conclusion["req_seq"], 2)


class JsSeqGuardTests(unittest.TestCase):
    def test_node_guard_race_script_passes(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("环境中没有 node，跳过前端序号守卫测试")
        script = os.path.join(ROOT, "tests", "js", "test_plan_guard.cjs")
        proc = subprocess.run(
            [node, "--test", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0,
                         f"node 测试失败:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
