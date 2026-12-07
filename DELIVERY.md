# 交付说明：安装单“旧单复核 + 异步最轻单更新”

任务：老师改完挂法或砝码库存后，学生打开 `/plan` 时先复核手里最近一次算出的最轻单；
复核通过即显示「**可挂，最轻方案待确认**」并后台重算确认，否则收起旧单显示
「**正在计算**」；等待期间仍可登记/撤销实挂，提交后按新数据重新核对；页面只接受
按当前设计与实挂算出的最轻单或无解结论，无解时保留实挂；并自测“旧单沿用、撤下、
登记后旧结果迟到”三个场景。

## 一、实现内容

### 1. 新增/修改文件

| 文件 | 说明 |
| --- | --- |
| `app/plan_state.py`（新增，272 行） | 旧单独立复核核心 `verify_old_plan()` / `review_last_plan()`、数据指纹、实挂提交解析与登记/撤销服务（`register_actual` / `revoke_actual`）。 |
| `app/plan_api.py`（新增，133 行） | 蓝图：`GET /api/plan/fragment?seq=N`（按当前数据求解并返回 `_plan_region.html` 片段，回显 seq/data_rev/commit 头）、`GET /api/plan/state`（复核结论 JSON）；可选演示延迟钩子 `?delay_ms=`（仅 `PLAN_DEMO=1` 时开放，上限 10s）。 |
| `app/db.py`（修改） | 新增 KV：`data_rev`（数据版本，设计/实挂变更即 +1）、`plan_snapshot`（最近一次 **ok 最轻单**快照）、`plan_conclusion`（最近一次任意状态结论）、`plan_seq`；`bump_data_rev()` 与 `commit_compute(payload, expected_rev)` 在 `BEGIN IMMEDIATE` 事务内做版本守卫，过期计算不落库。 |
| `app/__init__.py`（修改） | `GET /plan` 改为“先取快照→当前数据复核→按复核状态首屏渲染”；`/design` 保存后推进 `data_rev`（旧快照保留）；`/actual/<rod>` 与 `/revoke` 复用 `plan_state`，按 `Accept: application/json` / `X-Requested-With` / JSON body 协商返回 JSON，否则保持原 302 表单行为（旧测试与无 JS 流程不变）；注册新蓝图。 |
| `app/templates/plan.html`（重写为 15 行外壳） | 仅保留 `#plan-region`（带 `data-data-rev` / `data-review-state`）、toast 与 `plan.js`；内容全部进入区域 partial。 |
| `app/templates/_plan_region.html`（新增，205 行） | 首屏与异步片段共用：`reuse` 渲染「可挂，最轻方案待确认」横幅 + 复核视图旧单；`calculating` 渲染“正在计算…”、未通过原因、骨架屏，以及**每根杆的等待期登记/撤销表单**；权威新结果放 `<noscript>` 兜底；片段模式渲染最新最轻单/无解 + 一致性确认条。 |
| `app/templates/_macros.html`（修改） | 原 `plan.html` 内的 `rod_card` 宏移为共享宏 `plan_rod_card`（新增“旧单复核可挂”标记，其余 markup/字段不变）。 |
| `app/static/plan.js`（新增，171 行，原生 JS 无构建） | `createSeqGuard()` 单调序号守卫（可在 Node 中 require 自测）；提交/撤销表单事件委托 → fetch JSON → 成功后发起新一轮片段；响应仅当 `seq` 为最新轮且服务端回显一致才 `innerHTML` 替换；迟到旧结果 `console.info` 丢弃；失败显示可重试面板；toast 提示。 |
| `app/static/style.css`（修改） | 待确认横幅、旋转 spinner、骨架 shimmer、计算面板、等待期快捷表单网格、确认条、toast 等样式。 |
| `tests/test_plan_review.py`（新增，418 行，24 个用例） | 见“实测结果”。 |
| `tests/js/test_plan_guard.cjs`（新增，51 行，3 个 Node 用例） | 前端序号守卫竞态。 |
| `scripts/demo_plan_flow.py`（新增，244 行） | 零依赖 HTTP 演示脚本，9 步 41 项检查，含真实慢请求竞态。 |
| `README.md`、`.gitignore`（修改） | 文档与本地运行产物忽略（`.runlibs/`、`demo-output/`）。 |
| `app/solver.py`、`app/forms.py`、`app/seed.py`、`app/static/editor.js`、`app/templates/design.html`、`base.html`、`Dockerfile`、`docker-compose.yml`、`requirements.txt`、`wsgi.py` 及原有两个测试文件 | **未改动**，原 40 个测试全部保持通过。 |

### 2. 旧单复核的六条硬性校验（`verify_old_plan`，独立于求解器最优选择）

1. **逐根对应**：`set(旧单.keys()) == set(当前杆 id)`，缺杆/多杆分别给出原因；
2. **各杆仍能配平**：用旧单自己的砝码选法，按当前树形挂法后序重算每棵子串整串重量（含其内部砝码），再逐杆计算 `纸饰力矩 + Σ(子串重量×挂点距离) + 砝码质量×孔位距离`，必须为 0；
3. **砝码与孔位可用**：型号只能是当前两种配置（拒绝 bool/越界），孔位整数且仍在该杆 `holes` 中；
4. **总用量不超库存**：旧单 A/B 枚数 ≤ 当前 `weights[*].count`；
5. **与有效实挂一致**：复用 `solver._normalize_actual` 归一化（已删杆、失效孔位等无效实挂产生警告并忽略），对每条有效实挂要求旧单选项 `{type, hole_pos}` 完全相等（含“确认不加配重”）；
6. 设计本身先过 `validate_design`（单根树、≤32 杆、≤2 子、整数取值等）。

全部通过时构造与 solver `ok` 结果同构的 `view`（含 `plan/used/remaining/total_mass/rod_mass/subtree_weight/torque/actual_usage/locked/warnings` 与 `plan_source="snapshot"`），模板无需区分数据来源即可渲染旧单。

### 3. 两阶段页面状态机与竞态防护

- 打开 `/plan`（服务端一次请求内完成复核 + 当前数据求解；GET 不写业务数据）：
  - `reuse` → 立即渲染旧单卡片 +  exact 文案 **可挂，最轻方案待确认** + 后台重算 spinner；
  - `calculating`（无快照/上次是无解/任一校验失败）→ 不渲染旧单卡片，显示 **正在计算…**、原因列表与骨架屏；等待区提供全部杆的登记/撤销表单。
- 浏览器 `plan.js` 加载后必发一轮 `/api/plan/fragment`：reuse 时做“待确认”的权威核对（结果与旧单相同显示绿色“仍是最轻方案”，不同显示蓝色替换说明）；calculating 时把加载态替换为最终最轻单或无解面板。
- 登记/撤销走同一 `/actual/<rod>` 路由的 JSON 协商；成功后 `guard.next()` 开启新一轮计算。
- **迟到旧结果双层丢弃**：
  - 前端单调 `seq`：旧轮响应到达时 `seq !== latest` 即不写 DOM（Node 竞态测试固化该算法）；
  - 后端 `data_rev` 守卫：片段请求开始读版本，`commit_compute` 提交时在 `BEGIN IMMEDIATE` 事务内复核，版本已被登记/撤销/设计保存推进则回滚并返回 `X-Plan-Commit: stale`，快照/结论/序号均不写入。双线程确定性测试与跨 2 个 gunicorn worker 的真实 HTTP 竞态演示均验证。
- 无解时：只写 `plan_conclusion`，**不覆盖** `plan_snapshot` 中的最近最轻单；实挂记录原样保留并在页面展示；撤销冲突实挂后复核自动恢复 reuse。

### 4. Docker Compose 启动方式（交付路径，未改编排）

```bash
docker compose up --build        # 浏览器 http://localhost:8000
# 另开终端跑演示脚本（容器映射 8000 后，在宿主机）：
python3 scripts/demo_plan_flow.py
# 想在演示中肉眼看到“正在计算/旧结果迟到”的慢请求：
#   给服务设置 PLAN_DEMO=1（可在 compose 的 environment 中临时加，或本地等价运行）
```

数据仍在命名卷 `mobile_data` 的 SQLite 中；`docker compose down -v` 清除。

## 二、实测结果（本沙箱真实执行）

环境：Linux x86_64，Python 3.11.2；Flask 3.1.3 / Werkzeug 3.1.9 / Jinja2 3.1.6
（使用仓库随附 `.pylibs`）；gunicorn 23.0.0（按 `requirements.txt` 同版本 wheel 装入
`.runlibs`）；Node v22.23.4。证据原文：`demo-output/unittest-verbose.txt`、
`demo-output/test-results.txt`、`demo-output/node-guard.txt`、
`demo-output/demo-transcript.txt`、`demo-output/env.txt`。

### 1. 单元/路由测试：64 个 Python 用例全部 OK，3 个 Node 用例全部 pass

命令：

```bash
PYTHONPATH=/workspace/.pylibs/lib/python3.11/site-packages \
  python3 -m unittest discover -s tests -v   # Ran 64 tests ... OK
node --test tests/js/test_plan_guard.cjs     # tests 3 / pass 3 / fail 0
```

- 原有 `tests/test_solver.py`（27）+ `tests/test_app.py`（13）= **40 个基线用例零改动全部通过**，
  证明传统表单 302、无 JS 页面内容、既有业务行为无回归。
- 新增 `tests/test_plan_review.py` 24 个用例全部通过，其中直接对应三个指定自测场景：
  - **旧单沿用**：`test_fragment_persists_snapshot_then_reopen_reuses`、
    `test_seed_old_plan_passes_all_checks`、`test_matching_valid_actual_still_reuses`、
    `test_teacher_cuts_inventory_..._then_restored_reuses`（库存 4→0 撤下、改回 4 恢复 reuse）；
  - **撤下（旧单收起/无解保留实挂）**：`test_first_open_shows_calculating_but_noscript_has_solution`、
    `test_extra_rod...`/`test_missing_rod...`/`test_removed_hole...`/`test_inventory_cut...`/
    `test_weight_mass_change_breaks_torque`/`test_hanger_position_change...`/`test_tampered_plan...`/
    `test_register_conflicting_actual_with_json_then_revoke_restores`；
  - **登记后旧结果迟到**：`test_stale_compute_after_registration_is_rejected_by_rev_guard`
    用 `threading.Event` 屏障让 A 轮在 solve 内停住，主线程登记 `R=不加配重`（rev 1→2），
    B 轮基于 rev=2 先提交，再放行 A；断言 A 响应 `X-Plan-Commit: stale`、seq 回显 1、
    快照仍是种子单 `R={A@-50}`（seq=1）、最新结论为 B 的 infeasible@rev2；
    前端算法由 `tests/js/test_plan_guard.cjs` 验证 seq=1 旧结果在 seq=2 生效后被丢弃。

### 2. 真实 HTTP 演示（gunicorn，2 workers，与 Dockerfile CMD 等价）：41/41 检查通过

启动命令（沙箱无 Docker，见“余项”）：

```bash
PLAN_DEMO=1 PYTHONPATH=/workspace:/workspace/.runlibs:/workspace/.pylibs/lib/python3.11/site-packages \
  python3 -m gunicorn --bind 127.0.0.1:8000 --workers 2 --timeout 60 --chdir /workspace wsgi:app
python3 scripts/demo_plan_flow.py
# 结果：共 41 项检查，通过 41 项，失败 0 项（退出码 0）
```

关键实测摘录（完整见 `demo-output/demo-transcript.txt`）：

- 首次 `GET /plan`：`正在计算=True`、待确认横幅不出现、`plan.js` 已加载、noscript 含种子解；
  首轮片段 `X-Plan-Commit: committed`、`X-Plan-Seq-Echo: 1`。
- 二次 `GET /plan`：页面含 **`可挂，最轻方案待确认`** 与 `旧单复核通过`，三杆与 `-50` 孔位在页；
  `/api/plan/state` → `reuse`；第二轮片段含“仍是配重总量最轻方案”。
- 老师把 A 库存 4→0（`POST /design` 实测 **302**）：state → `calculating`，
  原因“旧单 A 型砝码共需 1 枚，超过当前库存 0 枚”；`/plan` 含“正在计算”、库存原因、
  noscript“当前条件下无解”；片段为无解且快照 seq 仍为 1/2 的 ok 种子单。
- 库存改回 4：state 恢复 `reuse`，横幅重现（旧单沿用闭环）。
- **竞态实测（跨 2 个 gunicorn worker）**：A=`seq=10&delay_ms=2000` 在途（2.0s），
  0.7s 后 `POST /actual/R {choice:none}` 返回 200 `data_rev=4`；B=`seq=11` 立即返回
  `committed` 且含无解；A 迟到后响应头 `X-Plan-Seq-Echo: 10`、**`X-Plan-Commit: stale`**，
  响应体仍是登记前旧单（将被前端守卫丢弃）；驱动按最新 seq=11 判定拒绝 A；
  事后 `/api/plan/state` 为 calculating（R 与旧单不一致）且 `snapshot_seq=2` 未被覆盖；
  撤销 R 后 state 恢复 reuse、横幅重现。
- `/static/plan.js`、`/static/style.css` 均 200。

### 3. 交付前核对

- 全部新增/修改 Python 通过 `py_compile`；Flask 应用工厂可创建，路由表含
  `/plan`、`/design`、`/actual/<rod_id>`、`/actual/<rod_id>/revoke`、
  `/api/plan/state`、`/api/plan/fragment` 及 `/`。
- 以 `git show HEAD:<file>` 逐文件比对：`solver.py / forms.py / seed.py / editor.js /
  design.html / base.html / Dockerfile / docker-compose.yml / requirements.txt / wsgi.py`
  与原基线逐字节一致；改动仅集中在上述清单。
- 测试与演示均针对最终落盘代码运行（最后一次全量测试在模板防御性小改之后复跑，64 OK）。

## 三、余项与限制（如实说明）

1. **本沙箱没有 Docker**：`command -v docker` 无结果、无 `/var/run/docker.sock`、
   无 sudo，当前用户 uid=1001，因此未能在此环境实际执行 `docker compose up --build`。
   `Dockerfile` 与 `docker-compose.yml` 未做任何改动（仍为 `python:3.11-slim` +
   `pip install -r requirements.txt` + gunicorn 2 workers + 命名卷）；
   我用与镜像内相同的 Flask 3.1.3、gunicorn 23.0.0、相同 CMD
   `gunicorn --bind 0.0.0.0:8000 --workers 2 --timeout 60 wsgi:app`（仅绑定地址改为
   127.0.0.1）完成了等价启动与全部 HTTP 验证。在具备 Docker 的交付环境执行
   `docker compose up --build` 即可复现；如构建时 PyPI 不可达需配置镜像源（基线如此）。
2. **未做真实图形浏览器点击/录屏**（环境无 Chromium/Firefox）。前端行为由三层保证：
   Node 序号守卫单测、Flask 片段/JSON 端到端测试、41 项 HTTP 演示；`plan.js` 为原生
   ES5 风格语法、无构建步骤，浏览器直接加载。建议交付方在浏览器按 README 步骤人工点一遍
   “改库存→重开→登记→撤销”。
3. 演示慢请求钩子 `?delay_ms=` 仅在 `PLAN_DEMO=1` 时生效，Compose 默认不设置该变量，
   正常使用延迟为求解毫秒级；`PLAN_COMPUTE_DELAY_MS` 可给所有计算加固定延迟（演示用）。
4. 并发正确性：后端版本守卫依赖 SQLite 单文件 + `BEGIN IMMEDIATE` 事务内读版本/写结果，
   已在 gunicorn 2 worker 的真实竞态中验证；更高并发/多机部署若换用其他数据库需保留
   “版本号条件提交”语义。
5. 未执行 git commit（用户未要求提交）。平台初始 git 索引被置空（HEAD 中所有文件在
   索引里显示为暂存删除、工作区文件显示为未跟踪，属环境快照状态），我未改动该 git 状态；
   所有改动都在工作区文件中，`DELIVERY.md` 与 `demo-output/` 证据均在 `/workspace` 下。
6. 体验细节：异步片段到达时会整体替换 `#plan-region`，若学生恰好在后台确认返回的瞬间
   正在填写未提交的登记表单，未提交输入会被新片段重置（求解通常毫秒级，且提交后本身会
   刷新）；后续可把表单草稿状态在替换前保存/恢复。
7. “复核通过”按需求语义只保证旧单当前**可挂且合规**（六项校验），不宣称它仍是全局最优；
   “是否最轻”由随后的权威计算确认并以确认条/替换体现，即文案中的“待确认”。
