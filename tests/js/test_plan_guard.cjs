/* 安装单前端序号守卫的竞态自测：
 * 模拟“打开页面发起计算 A(seq=1) → 等待期间登记实挂成功 → 发起计算 B(seq=2)
 * → B 先返回并应用 → A 的旧结果迟到”，断言只有最新一轮允许写页面。
 * 运行：node --test tests/js/test_plan_guard.cjs
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const { createSeqGuard } = require(path.join(__dirname, "..", "..", "app", "static", "plan.js"));

test("登记实挂后，迟到的旧计算结果被序号守卫丢弃", () => {
  const guard = createSeqGuard();

  // 打开安装单：第 1 轮计算发出（服务端可能较慢）。
  const openSeq = guard.next();
  assert.equal(openSeq, 1);
  assert.equal(guard.current(), 1);

  // 等待期间学生登记/撤销实挂，提交成功后按新数据发起第 2 轮。
  const changeSeq = guard.next();
  assert.equal(changeSeq, 2);

  // 新结果先到：是最新一轮，允许更新页面。
  assert.equal(guard.isLatest(changeSeq), true);
  assert.equal(guard.isLatest(openSeq), false);

  // 旧结果迟到：守卫拒绝。
  assert.equal(guard.isLatest(openSeq), false);
});

test("连续多次提交时只有最后一轮生效", () => {
  const guard = createSeqGuard();
  const seqs = [guard.next(), guard.next(), guard.next()];
  assert.deepEqual(seqs, [1, 2, 3]);
  for (const seq of [1, 2]) {
    assert.equal(guard.isLatest(seq), false);
  }
  assert.equal(guard.isLatest(3), true);
});

test("守卫初始计数为 0，首轮序号为 1", () => {
  const guard = createSeqGuard();
  assert.equal(guard.current(), 0);
  assert.equal(guard.next(), 1);
  assert.equal(guard.isLatest(1), true);
  assert.equal(guard.isLatest(2), false);
});
