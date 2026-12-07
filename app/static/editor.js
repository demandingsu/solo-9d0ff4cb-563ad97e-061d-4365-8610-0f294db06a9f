/* 设计录入页：动态增删横杆与各类行，提交前重新连续编号并同步隐藏计数。 */
(function () {
  "use strict";

  var wrap = document.getElementById("rods-wrap");
  var orderInput = document.getElementById("rod-order");
  var tpl = document.getElementById("rod-template");
  var addRodBtn = document.getElementById("add-rod");
  var MAX_RODS = 32;

  function nextIndex() {
    var max = -1;
    wrap.querySelectorAll(".edit-card").forEach(function (card) {
      var i = parseInt(card.dataset.idx, 10);
      if (!isNaN(i) && i > max) max = i;
    });
    return max + 1;
  }

  function syncOrder() {
    var ids = [];
    wrap.querySelectorAll(".edit-card").forEach(function (card) {
      ids.push(card.dataset.idx);
    });
    orderInput.value = ids.join(",");
    addRodBtn.disabled = ids.length >= MAX_RODS;
  }

  function renumberGroup(group) {
    var kind = group.dataset.kind;
    var rows = group.querySelectorAll(".rows .row-line");
    rows.forEach(function (row, i) {
      row.dataset.i = i;
      row.querySelectorAll("input, select").forEach(function (el) {
        el.name = el.name.replace(/-(orn|hole|hanger)-\d+-/, "-" + kind + "-" + i + "-");
      });
    });
    group.querySelector(".row-count").value = rows.length;
    var addBtn = group.querySelector(".add-row");
    if (addBtn.dataset.max) {
      addBtn.disabled = rows.length >= parseInt(addBtn.dataset.max, 10);
    }
  }

  function renumberCard(card) {
    card.querySelectorAll(".subgroup").forEach(renumberGroup);
  }

  wrap.addEventListener("click", function (ev) {
    var addRow = ev.target.closest(".add-row");
    var removeRow = ev.target.closest(".remove-row");
    var removeRod = ev.target.closest(".remove-rod");

    if (addRow) {
      var group = addRow.closest(".subgroup");
      var rows = group.querySelector(".rows");
      var i = rows.querySelectorAll(".row-line").length;
      var clone;
      if (group.dataset.kind === "hanger") {
        clone = buildHangerRow(group, i);
      } else {
        clone = buildPosRow(group, i);
      }
      rows.appendChild(clone);
      renumberGroup(group);
      return;
    }
    if (removeRow) {
      var row = removeRow.closest(".row-line");
      var grp = row.closest(".subgroup");
      row.remove();
      renumberGroup(grp);
      return;
    }
    if (removeRod) {
      removeRod.closest(".edit-card").remove();
      syncOrder();
    }
  });

  function buildPosRow(group, i) {
    var card = group.closest(".edit-card");
    var idx = card.dataset.idx;
    var kind = group.dataset.kind;
    var div = document.createElement("div");
    div.className = "row-line";
    div.dataset.i = i;
    var holeOnly = kind === "hole";
    div.innerHTML =
      '<label>距离（mm）<input type="number" step="1" name="rod-' + idx + "-" + kind +
      "-" + i + '-pos" placeholder="如 -50"></label>' +
      (holeOnly
        ? ""
        : '<label>重量（克）<input type="number" step="1" min="1" name="rod-' + idx +
          "-" + kind + "-" + i + '-weight"></label>') +
      '<button type="button" class="btn btn-small btn-danger remove-row">删除</button>';
    return div;
  }

  function buildHangerRow(group, i) {
    var card = group.closest(".edit-card");
    var idx = card.dataset.idx;
    var div = document.createElement("div");
    div.className = "row-line";
    div.dataset.i = i;
    div.innerHTML =
      '<label>挂点距离（mm）<input type="number" step="1" name="rod-' + idx +
      "-hanger-" + i + '-pos" placeholder="如 40"></label>' +
      '<label>下挂杆编号<input type="text" name="rod-' + idx + "-hanger-" + i +
      '-child_id" placeholder="如 R"></label>' +
      '<button type="button" class="btn btn-small btn-danger remove-row">删除</button>';
    return div;
  }

  addRodBtn.addEventListener("click", function () {
    if (wrap.querySelectorAll(".edit-card").length >= MAX_RODS) return;
    var idx = nextIndex();
    var html = tpl.innerHTML.replace(/__IDX__/g, String(idx));
    var holder = document.createElement("div");
    holder.innerHTML = html.trim();
    var card = holder.firstElementChild;
    wrap.appendChild(card);
    renumberCard(card);
    syncOrder();
    card.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  document.getElementById("design-form").addEventListener("submit", function () {
    wrap.querySelectorAll(".edit-card").forEach(renumberCard);
    syncOrder();
  });

  wrap.querySelectorAll(".edit-card").forEach(renumberCard);
  syncOrder();
})();
