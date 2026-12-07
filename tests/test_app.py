"""Flask 路由端到端测试 + 设计表单解析测试。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.forms import parse_design_form
from app.seed import seed_design


class FormStub(dict):
    def get(self, key, default=None):
        return self[key] if key in self else default


def seed_form_data():
    d = seed_design()
    data = FormStub()
    data["weight_a_mass"] = str(d["weights"][0]["mass"])
    data["weight_a_count"] = str(d["weights"][0]["count"])
    data["weight_b_mass"] = str(d["weights"][1]["mass"])
    data["weight_b_count"] = str(d["weights"][1]["count"])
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
    return data


class FormParseTests(unittest.TestCase):
    def test_parse_seed_form_roundtrip(self):
        design, errors = parse_design_form(seed_form_data())
        self.assertEqual(errors, [])
        self.assertEqual(len(design["rods"]), 3)
        ids = [r["id"] for r in design["rods"]]
        self.assertEqual(ids, ["T", "L", "R"])
        t = design["rods"][0]
        self.assertEqual(t["hangers"][0]["child_id"], "L")
        self.assertEqual(t["hangers"][0]["pos"], -80)

    def test_blank_rows_are_skipped(self):
        data = seed_form_data()
        # 追加一行全空纸饰
        data["rod-1-orn_count"] = "3"
        data["rod-1-orn-2-pos"] = ""
        data["rod-1-orn-2-weight"] = ""
        design, errors = parse_design_form(data)
        self.assertEqual(errors, [])
        self.assertEqual(len(design["rods"][1]["ornaments"]), 2)

    def test_non_integer_distance_reported(self):
        data = seed_form_data()
        data["rod-0-hole-0-pos"] = "abc"
        _design, errors = parse_design_form(data)
        self.assertTrue(any("整数" in e for e in errors))

    def test_missing_weight_mass_reported(self):
        data = seed_form_data()
        data["weight_a_mass"] = ""
        _design, errors = parse_design_form(data)
        self.assertTrue(any("单枚重量" in e for e in errors))


class AppRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": os.path.join(self.tmp.name, "test.sqlite"),
            "WTF_CSRF_ENABLED": False,
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_redirects_to_plan(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/plan", resp.headers["Location"])

    def test_plan_page_shows_seed_solution(self):
        resp = self.client.get("/plan")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("配重安装单", body)
        self.assertIn("10 克", body)          # 配重总重
        self.assertIn("杆「R」", body)
        self.assertIn("-50", body)            # R 的孔位

    def test_design_page_renders(self):
        resp = self.client.get("/design")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("吊饰设计录入", resp.get_data(as_text=True))

    def test_register_actual_none_and_revoke_recalculates(self):
        # R 杆确认不加配重 → 该杆无法平衡 → 整体无解，安装单撤下但记录保留
        resp = self.client.post("/actual/R", data={"choice": "none"}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("当前条件下无解", body)
        self.assertIn("已确认：", body)  # 实挂记录仍展示
        # 撤销后恢复安装单
        resp = self.client.post("/actual/R/revoke", follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("配重安装单", body)
        self.assertNotIn("当前条件下无解", body)

    def test_register_actual_weight_different_from_plan_is_kept(self):
        # R 杆实挂 B(25g)@-50：力矩 -1250 不能抵消 +500 → 锁定下无解，但记录照实保留
        resp = self.client.post("/actual/R", data={
            "choice": "weight", "weight_type": "1", "hole_pos": "-50",
        }, follow_redirects=True)
        body = resp.get_data(as_text=True)
        self.assertIn("当前条件下无解", body)
        self.assertIn("已登记实挂", body)
        self.assertIn("B", body)
        # 撤销恢复
        self.client.post("/actual/R/revoke", follow_redirects=True)
        resp = self.client.get("/plan")
        self.assertIn("配重安装单", resp.get_data(as_text=True))

    def test_register_invalid_hole_rejected(self):
        resp = self.client.post("/actual/R", data={
            "choice": "weight", "weight_type": "0", "hole_pos": "999",
        }, follow_redirects=True)
        self.assertIn("配重孔不在该杆上", resp.get_data(as_text=True))

    def test_design_save_and_stale_actual_cleanup(self):
        # 先登记一条 R 的实挂
        self.client.post("/actual/R", data={"choice": "none"})
        # 保存一份删除了 R 杆的新设计（只留 T、L，去掉挂点引用）
        data = FormStub()
        data.update(weight_a_mass="10", weight_a_count="4",
                    weight_b_mass="25", weight_b_count="2")
        data["rod_order"] = "0,1"
        data["rod-0-id"] = "T"
        data["rod-0-weight"] = "8"
        data["rod-0-orn_count"] = "0"
        data["rod-0-hole_count"] = "1"
        data["rod-0-hole-0-pos"] = "60"
        data["rod-0-hanger_count"] = "1"
        data["rod-0-hanger-0-pos"] = "0"
        data["rod-0-hanger-0-child_id"] = "L"
        data["rod-1-id"] = "L"
        data["rod-1-weight"] = "5"
        data["rod-1-orn_count"] = "0"
        data["rod-1-hole_count"] = "0"
        data["rod-1-hanger_count"] = "0"
        resp = self.client.post("/design", data=data, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertNotIn("杆「R」", body)
        # 旧实挂已清理，页面无已确认标记
        self.assertNotIn("已确认实挂", body)

    def test_invalid_design_save_shows_flash_and_keeps_page(self):
        data = seed_form_data()
        data["weight_a_mass"] = "-3"
        resp = self.client.post("/design", data=data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("单枚重量", resp.get_data(as_text=True))

    def test_revoke_unknown_rod_is_noop(self):
        resp = self.client.post("/actual/NOPE/revoke", follow_redirects=True)
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
