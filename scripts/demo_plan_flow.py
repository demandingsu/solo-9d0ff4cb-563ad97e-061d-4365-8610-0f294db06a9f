#!/usr/bin/env python3
"""安装单复核流程的 HTTP 演示脚本（仅用标准库）。

配合 `docker compose up`（或本地 gunicorn/python wsgi）运行：

    python3 scripts/demo_plan_flow.py                 # 默认 http://127.0.0.1:8000
    DEMO_BASE=http://host:8000 python3 scripts/demo_plan_flow.py

演示链路：
  1. 首次打开 /plan：无旧单 → 显示“正在计算”，noscript 内有当前种子解；
  2. JS 自动计算片段落库为“最近一次最轻单”；
  3. 再次打开 /plan：旧单复核通过 → 首屏「可挂，最轻方案待确认」；
  4. 后台确认计算返回“仍是最轻方案”；
  5. 老师把 A 库存 4→0：旧单复核失败 → 收起旧单、正在计算、权威结论无解；
  6. 库存改回 4：旧单重新通过 → 旧单沿用；
  7. 竞态：慢计算 A(seq=10, delay) 在途时登记 R=不加配重，新计算 B(seq=11)
     先返回无解；A 迟到 → 服务端版本守卫 X-Plan-Commit: stale，前端 seq 守卫丢弃；
  8. 撤销实挂 → 旧单再次沿用。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("DEMO_BASE", "http://127.0.0.1:8000").rstrip("/")
CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None  # 不自动跟随，便于演示脚本核对 302


_OPENER = urllib.request.build_opener(_NoRedirect)


def call(method: str, path: str, data=None, headers=None, timeout=30):
    url = BASE + path
    hdrs = {"Accept": "text/html"}
    body = None
    if data is not None:
        if isinstance(data, (dict, list)) and headers and headers.get("Content-Type") == "application/json":
            body = json.dumps(data).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        elif isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", "replace")


def state():
    st, _, body = call("GET", "/api/plan/state", headers={"Accept": "application/json"})
    return st, json.loads(body)


def seed_form(overrides=None):
    """与 app/seed.py 一致的三杆种子设计表单。"""
    d = {
        "weights": [{"mass": 10, "count": 4}, {"mass": 25, "count": 2}],
        "rods": [
            {"id": "T", "weight": 8, "ornaments": [],
             "holes": [{"pos": -120}, {"pos": -60}, {"pos": 60}, {"pos": 120}],
             "hangers": [{"pos": -80, "child_id": "L"}, {"pos": 40, "child_id": "R"}]},
            {"id": "L", "weight": 5,
             "ornaments": [{"pos": -60, "weight": 5}, {"pos": 60, "weight": 5}],
             "holes": [{"pos": -70}, {"pos": 70}], "hangers": []},
            {"id": "R", "weight": 5,
             "ornaments": [{"pos": -30, "weight": 5}, {"pos": 65, "weight": 10}],
             "holes": [{"pos": -50}, {"pos": 50}], "hangers": []},
        ],
    }
    data = {
        "weight_a_mass": "10", "weight_a_count": "4",
        "weight_b_mass": "25", "weight_b_count": "2",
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


def main() -> int:
    print(f"=== 安装单复核流程演示  BASE={BASE} ===")

    print("\n[1] 首次打开 /plan（数据库无历史快照）")
    st, _h, body = call("GET", "/plan")
    check("GET /plan 200", st == 200, f"status={st}")
    check("首屏显示“正在计算”", "正在计算" in body)
    check("首屏不直接显示待确认横幅", "可挂，最轻方案待确认" not in body)
    check("页面加载 plan.js 控制器", "plan.js" in body)
    check("noscript 兜底含种子最轻单", "配重安装单" in body and "-50" in body)

    print("\n[2] 前端发起首轮权威计算片段 seq=1（落库为最近最轻单）")
    st, hdrs, frag = call("GET", "/api/plan/fragment?seq=1")
    check("fragment 200", st == 200, f"status={st}")
    check("seq 回显=1", hdrs.get("X-Plan-Seq-Echo") == "1", hdrs.get("X-Plan-Seq-Echo"))
    check("提交守卫 committed", hdrs.get("X-Plan-Commit") == "committed", hdrs.get("X-Plan-Commit"))
    check("片段含种子方案 R=A@-50", "配重安装单" in frag and "杆「R」" in frag and "-50" in frag)

    print("\n[3] 再次打开 /plan：复核最近一次最轻单 → 旧单沿用")
    st, _h, body = call("GET", "/plan")
    check("显示「可挂，最轻方案待确认」", "可挂，最轻方案待确认" in body)
    check("显示“旧单复核通过”徽标", "旧单复核通过" in body)
    check("旧单内容逐杆在页", "杆「T」" in body and "杆「L」" in body and "杆「R」" in body)
    st, j = state()
    check("/api/plan/state=reuse", j["review"]["state"] == "reuse", j["review"]["state"])

    print("\n[4] 后台确认计算 seq=2：与旧单一致")
    st, hdrs, frag = call("GET", "/api/plan/fragment?seq=2")
    check("确认条：仍是当前最轻方案", "仍是配重总量最轻方案" in frag)
    check("片段提交 committed", hdrs.get("X-Plan-Commit") == "committed")

    print("\n[5] 老师修改砝码库存：A 4 枚 → 0 枚（POST /design）")
    st, _h, _b = call("POST", "/design", data=seed_form({"weight_a_count": "0"}))
    check("设计保存 302 跳转", st == 302, f"status={st}")
    st, j = state()
    check("复核状态=calculating", j["review"]["state"] == "calculating", j["review"]["state"])
    check("复核原因点名库存", any("库存" in r for r in j["review"]["reasons"]),
          "；".join(j["review"]["reasons"])[:120])
    st, _h, body = call("GET", "/plan")
    check("旧单收起并显示正在计算", "正在计算" in body)
    check("页面给出库存失效原因", "库存" in body)
    check("noscript 给出无解结论", "当前条件下无解" in body)
    st, _h, frag = call("GET", "/api/plan/fragment?seq=3")
    check("新计算片段为无解", "当前条件下无解" in frag)

    print("\n[6] 老师把 A 库存改回 4 枚：旧单重新通过（旧单沿用）")
    st, _h, _b = call("POST", "/design", data=seed_form({"weight_a_count": "4"}))
    check("设计恢复保存 302", st == 302)
    st, j = state()
    check("复核状态恢复 reuse", j["review"]["state"] == "reuse", j["review"]["state"])
    st, _h, body = call("GET", "/plan")
    check("再次显示「可挂，最轻方案待确认」", "可挂，最轻方案待确认" in body)

    print("\n[7] 竞态：慢旧结果 A(seq=10, delay 2s) 在途时登记实挂，新结果 B(seq=11) 先到")
    race: dict = {}

    def slow_a():
        t0 = time.time()
        s, h, b = call("GET", "/api/plan/fragment?seq=10&delay_ms=2000", timeout=30)
        race["a_status"] = s
        race["a_commit"] = h.get("X-Plan-Commit")
        race["a_echo"] = h.get("X-Plan-Seq-Echo")
        race["a_rev"] = h.get("X-Plan-Data-Rev")
        race["a_body_old_plan"] = ("杆「R」" in b and "-50" in b and "配重安装单" in b)
        race["a_elapsed"] = round(time.time() - t0, 2)

    ta = threading.Thread(target=slow_a, name="slow-old-A")
    ta.start()
    time.sleep(0.7)  # 等 A 在服务端读完 rev 并进入延迟

    st, h, b = call("POST", "/actual/R",
                    data={"choice": "none"},
                    headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
    reg_json = json.loads(b) if b else {}
    check("等待期间登记 R=不加配重（JSON）", st == 200 and reg_json.get("ok") is True,
          f"status={st} body={b[:120]}")

    st, hb, frag_b = call("GET", "/api/plan/fragment?seq=11")
    check("新计算 B(seq=11) 先返回且 committed",
          st == 200 and hb.get("X-Plan-Commit") == "committed",
          f"status={st} commit={hb.get('X-Plan-Commit')}")
    check("B 按新实挂给出无解", "当前条件下无解" in frag_b)
    check("B 回显 seq=11", hb.get("X-Plan-Seq-Echo") == "11")

    ta.join(timeout=10)
    check("A 迟到响应已返回", not ta.is_alive(), f"elapsed={race.get('a_elapsed')}s")
    check("A 回显 seq=10（前端可识别为旧轮次）", race.get("a_echo") == "10", str(race.get("a_echo")))
    check("A 的旧结果被服务端版本守卫拒绝(stale)", race.get("a_commit") == "stale",
          str(race.get("a_commit")))
    check("A 响应体仍是登记前的旧最轻单（但前端会丢弃）", race.get("a_body_old_plan") is True)
    latest_seq = 11
    guard_accept_a = (int(race.get("a_echo") or -1) == latest_seq)
    check("前端 seq 守卫丢弃迟到的 A", guard_accept_a is False,
          f"latest={latest_seq} A.seq={race.get('a_echo')}")

    st, j = state()
    check("当前复核为 calculating（R 实挂与旧单不一致）", j["review"]["state"] == "calculating",
          j["review"]["state"])
    check("最近最轻单快照仍是种子单（seq=2，未被 A/B 覆盖）",
          j["snapshot_seq"] == 2, f"snapshot_seq={j['snapshot_seq']}")

    print("\n[8] 撤销 R 的实挂确认 → 按新数据重新核对 → 旧单再次沿用")
    st, _h, b = call("POST", "/actual/R/revoke",
                     headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
    rev_json = json.loads(b) if b else {}
    check("撤销返回 ok", st == 200 and rev_json.get("ok") is True, f"status={st}")
    st, j = state()
    check("复核状态恢复 reuse", j["review"]["state"] == "reuse", j["review"]["state"])
    st, _h, body = call("GET", "/plan")
    check("页面重新显示「可挂，最轻方案待确认」", "可挂，最轻方案待确认" in body)

    print("\n[9] 静态资源")
    for path in ("/static/plan.js", "/static/style.css"):
        st, _h, _b = call("GET", path)
        check(f"GET {path} 200", st == 200, f"status={st}")

    print("\n=== 演示检查汇总 ===")
    failed = [n for n, ok, _d in CHECKS if not ok]
    for n, ok, d in CHECKS:
        if not ok:
            print(f"  FAILED: {n} {d}")
    print(f"共 {len(CHECKS)} 项检查，通过 {len(CHECKS) - len(failed)} 项，失败 {len(failed)} 项。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
