/* 安装单复核/重算控制器（无构建依赖，原生 JS）。
 *
 * 页面打开时服务端已按“旧单复核”结果给出首屏：
 *   - 复核通过：直接显示旧单与「可挂，最轻方案待确认」，本脚本再发一次权威计算；
 *   - 复核不通过：服务端收起旧单并显示“正在计算”，本脚本的计算片段到达后替换区域。
 *
 * 等待期间所有实挂登记表单/撤销表单都被拦截为 fetch 提交；提交成功后发起新一轮
 * 计算。每轮计算携带单调递增 seq，响应只有在 seq 仍是最新一轮时才允许写入页面——
 * 因此“登记前发出的旧计算结果迟到”会被直接丢弃，页面只会被当前数据算出的
 * 最轻单或无解结论更新。
 */
(function () {
  "use strict";

  /* 纯序号守卫：可在 Node 中直接 require 做竞态自测（tests/js/test_plan_guard.cjs）。 */
  function createSeqGuard() {
    var latest = 0;
    return {
      next: function () { latest += 1; return latest; },
      current: function () { return latest; },
      isLatest: function (seq) { return seq === latest; }
    };
  }

  function createToast(host) {
    var timer = null;
    return {
      show: function (message, kind) {
        host.textContent = message;
        host.className = "toast toast-" + (kind === "error" ? "error" : "ok");
        host.hidden = false;
        if (timer) clearTimeout(timer);
        timer = setTimeout(function () { host.hidden = true; }, 3600);
      }
    };
  }

  function initPlanController() {
    var region = document.getElementById("plan-region");
    var toastHost = document.getElementById("plan-toast");
    if (!region || !toastHost) return;

    var guard = createSeqGuard();
    var toast = createToast(toastHost);

    function applyFragment(html, seq) {
      if (!guard.isLatest(seq)) {
        // 旧一轮结果迟到（典型：计算 A 在途时学生登记/撤销了实挂，新一轮 B 已发出）。
        console.info("[plan] 丢弃迟到的旧计算结果：seq=" + seq +
                     "，当前最新 seq=" + guard.current());
        return false;
      }
      region.innerHTML = html;
      region.dataset.reviewState = "fresh";
      region.dataset.updatedAt = new Date().toISOString();
      var revHeader = region.getAttribute("data-data-rev");
      return true;
    }

    function refresh(reason) {
      var seq = guard.next();
      var url = "/api/plan/fragment?seq=" + encodeURIComponent(seq);
      var live = document.getElementById("calc-live-text");
      if (live) live.textContent = "正在按当前设计与实挂计算（第 " + seq + " 轮）…";

      fetch(url, { headers: { "Accept": "text/html" }, credentials: "same-origin" })
        .then(function (resp) {
          if (!resp.ok) throw new Error("计算请求失败（HTTP " + resp.status + "）");
          var echo = resp.headers.get("X-Plan-Seq-Echo");
          var dataRev = resp.headers.get("X-Plan-Data-Rev");
          return resp.text().then(function (html) {
            return {
              html: html,
              echo: echo === null ? null : parseInt(echo, 10),
              dataRev: dataRev === null ? null : parseInt(dataRev, 10)
            };
          });
        })
        .then(function (out) {
          // 服务端回显的 seq 必须与本轮一致；不一致同样视为过期响应。
          if (Number.isFinite(out.echo) && out.echo !== seq) {
            console.warn("[plan] 响应 seq 回显不一致，丢弃：sent=" + seq + " echo=" + out.echo);
            return;
          }
          if (Number.isFinite(out.dataRev)) region.dataset.dataRev = String(out.dataRev);
          applyFragment(out.html, seq);
        })
        .catch(function (err) {
          if (!guard.isLatest(seq)) return; // 已有更新的一轮，错误也不覆盖页面
          region.innerHTML =
            '<section class="panel panel-bad"><h2>安装单计算暂时失败</h2>' +
            '<p class="reason">' + escapeHtml(String(err && err.message || err)) + "</p>" +
            '<p class="hint">实挂记录已保存在服务器，可重新打开本页或点击下方按钮重试。</p>' +
            '<button class="btn btn-primary" type="button" id="plan-retry-btn">重新计算</button></section>';
          var retry = document.getElementById("plan-retry-btn");
          if (retry) retry.addEventListener("click", function () { refresh("retry"); });
        });
    }

    function escapeHtml(s) {
      return s.replace(/[&<>"']/g, function (ch) {
        return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
      });
    }

    /* 事件委托：区域内容会被片段整体替换，委托在 #plan-region 上只需绑定一次。 */
    region.addEventListener("submit", function (ev) {
      var form = ev.target;
      if (!form || form.tagName !== "FORM") return;
      var action = form.getAttribute("action") || "";
      if (action.indexOf("/actual/") === -1) return; // 只拦截实挂登记/撤销表单
      ev.preventDefault();

      var submitBtn = form.querySelector("button[type=submit]");
      if (submitBtn) submitBtn.disabled = true;

      var body = new URLSearchParams();
      new FormData(form).forEach(function (value, key) { body.append(key, value); });

      fetch(action, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "X-Requested-With": "XMLHttpRequest",
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"
        },
        body: body.toString(),
        credentials: "same-origin"
      })
        .then(function (resp) {
          return resp.json().catch(function () {
            return { ok: false, errors: ["服务器返回了无法解析的响应。"] };
          }).then(function (data) { return { status: resp.status, data: data }; });
        })
        .then(function (out) {
          var data = out.data || {};
          if (out.status >= 400 || data.ok === false) {
            var msg = (data.errors && data.errors.join("；")) || data.message || "登记失败，请检查后重试。";
            toast.show(msg, "error");
            if (submitBtn) submitBtn.disabled = false;
            return;
          }
          toast.show(data.message || "实挂已更新，正在按新数据重新核对…", "ok");
          // 关键：提交后开启新一轮计算；此前在途的旧计算响应将被 seq 守卫丢弃。
          refresh("actual-change");
        })
        .catch(function (err) {
          toast.show("网络错误：" + (err && err.message ? err.message : err) +
                     "（若登记未成功请重试）", "error");
          if (submitBtn) submitBtn.disabled = false;
        });
    });

    // 打开安装单即发起权威计算：reuse 首屏用于“待确认”的后台核对；
    // calculating 首屏用于把“正在计算”替换为最终最轻单/无解结论。
    refresh("open");
  }

  var api = { createSeqGuard: createSeqGuard };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api; // Node 自测环境
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", initPlanController);
    } else {
      initPlanController();
    }
  }
})();
