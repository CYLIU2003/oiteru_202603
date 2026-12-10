(() => {
  "use strict";
  const page = document.getElementById("users-page");
  if (!page) return;
  const list = document.getElementById("users-grid");
  const search = document.getElementById("users-search");
  const filter = document.getElementById("users-filter");
  const notice = document.getElementById("users-notice");
  const menu = document.getElementById("users-context-menu");
  const dialog = document.getElementById("users-delete-dialog");
  const cancel = document.getElementById("users-delete-cancel");
  const confirm = document.getElementById("users-delete-confirm");
  const error = document.getElementById("users-delete-error");
  let selected = null, menuRow = null, target = null, opener = null, deleting = false;
  let sortKey = "number", sortDirection = 1;
  const rows = () => Array.from(list.querySelectorAll(".user-row"));
  function showNotice(message, failed = false) {
    notice.textContent = message; notice.hidden = false;
    notice.classList.toggle("is-error", failed);
  }
  function selectRow(row, focus = false) {
    selected = row;
    for (const item of rows()) {
      item.classList.toggle("is-selected", item === row);
      item.tabIndex = item === row ? 0 : -1;
    }
    document.getElementById("users-selection").textContent = row ? `利用者 ${row.dataset.userNumber}（ID：${row.dataset.userId}）を選択` : "選択なし";
    if (focus && row) row.focus();
  }
  function closeMenu(restoreFocus = false) {
    const row = menuRow;
    menu.hidden = true; menuRow = null;
    list.querySelectorAll("[data-user-menu]").forEach(button => button.setAttribute("aria-expanded", "false"));
    if (restoreFocus && row?.isConnected) row.focus();
  }
  function openMenu(row, x, y) {
    closeMenu(); selectRow(row); menuRow = row;
    document.getElementById("users-menu-target").textContent = `利用者 ${row.dataset.userNumber} · ID ${row.dataset.userId}`;
    menu.querySelector("[data-menu-detail]").href = row.dataset.detailUrl;
    menu.querySelector("[data-menu-permission]").textContent = row.dataset.allow === "1" ? "利用を停止する" : "利用を許可する";
    menu.querySelector("[data-menu-uid]").textContent = row.querySelector("[data-card-uid-button]").dataset.revealed === "true" ? "カード番号を隠す" : "カード番号を表示";
    menu.hidden = false;
    const size = menu.getBoundingClientRect();
    const viewportWidth = document.documentElement.clientWidth, viewportHeight = document.documentElement.clientHeight;
    menu.style.left = `${Math.max(8, Math.min(x, viewportWidth - size.width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, viewportHeight - size.height - 8))}px`;
    row.querySelector("[data-user-menu]").setAttribute("aria-expanded", "true");
    menu.querySelector('[role="menuitem"]').focus();
  }
  function updateList() {
    const items = rows(), query = search.value.trim().toLowerCase();
    let visible = 0, first = null;
    for (const row of items) {
      const allowed = row.dataset.allow === "1";
      row.hidden = !((filter.value === "all" || (filter.value === "allowed") === allowed) && row.dataset.search.toLowerCase().includes(query));
      if (!row.hidden) { visible++; first ||= row; }
    }
    if (selected?.hidden || (selected && !selected.isConnected)) selectRow(null);
    if (!selected && first) first.tabIndex = 0;
    const allowed = items.filter(row => row.dataset.allow === "1").length;
    document.getElementById("users-total").textContent = items.length;
    document.getElementById("users-allowed").textContent = allowed;
    document.getElementById("users-blocked").textContent = items.length - allowed;
    document.getElementById("users-visible").textContent = `${visible} / ${items.length} 件`;
    const empty = document.getElementById("users-empty");
    empty.hidden = visible > 0;
    empty.textContent = items.length ? "条件に一致する利用者がいません。" : "登録されている利用者がいません。";
  }
  async function api(url, method, body) {
    const response = await fetch(url, {
      method, credentials: "same-origin", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": page.dataset.csrf },
      ...(body ? { body: JSON.stringify(body) } : {})
    });
    if (response.redirected || response.status === 401) throw new Error("ログイン期限が切れました。再ログインしてから操作してください。");
    const data = await response.json();
    if (!response.ok || !data.success) throw new Error(data.error?.message || (typeof data.error === "string" ? data.error : "操作できませんでした。画面を更新して再度お試しください。"));
    return data;
  }
  async function togglePermission(row) {
    const checkbox = row.querySelector("[data-user-allow]");
    if (checkbox.disabled) return;
    checkbox.disabled = true;
    try {
      const data = await api(`/api/user/${row.dataset.userId}/toggle_allow`, "POST");
      checkbox.checked = data.allow === 1; row.dataset.allow = String(data.allow);
      row.querySelector("[data-user-allow-label]").textContent = checkbox.checked ? "許可" : "停止";
      showNotice(`利用者 ${row.dataset.userNumber} の利用許可を変更しました。`); updateList();
    } catch (problem) { checkbox.checked = row.dataset.allow === "1"; showNotice(problem.message, true); }
    finally { checkbox.disabled = false; }
  }
  async function toggleUid(row) {
    const button = row.querySelector("[data-card-uid-button]"), field = row.querySelector("[data-card-uid-for]");
    if (button.disabled) return;
    if (button.dataset.revealed === "true") {
      field.textContent = "非表示"; button.textContent = "表示"; button.dataset.revealed = "false"; return;
    }
    button.disabled = true;
    try {
      const data = await api(`/api/admin/users/${row.dataset.userId}/card_uid`, "POST");
      field.textContent = data.card_uid || "未登録"; button.textContent = "隠す"; button.dataset.revealed = "true";
    } catch (problem) { showNotice(problem.message, true); }
    finally { button.disabled = false; }
  }
  function openDelete(row) {
    target = row; opener = row;
    document.getElementById("users-delete-target").textContent = `利用者 ${row.dataset.userNumber}（ID：${row.dataset.userId}）`;
    error.hidden = true; dialog.showModal();
  }
  list.addEventListener("contextmenu", event => {
    const row = event.target.closest(".user-row");
    if (!row) return;
    event.preventDefault(); openMenu(row, event.clientX, event.clientY);
  });
  list.addEventListener("click", event => {
    const row = event.target.closest(".user-row");
    if (!row) return;
    selectRow(row);
    const button = event.target.closest("[data-user-menu]");
    if (button) {
      if (menuRow === row && !menu.hidden) { closeMenu(true); return; }
      const rect = button.getBoundingClientRect(); openMenu(row, rect.right, rect.bottom + 3);
    } else if (event.target.closest("[data-card-uid-button]")) toggleUid(row);
  });
  list.addEventListener("change", event => {
    if (event.target.matches("[data-user-allow]")) togglePermission(event.target.closest(".user-row"));
  });
  list.addEventListener("keydown", event => {
    const row = event.target.closest(".user-row");
    if (!row) return;
    if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
      event.preventDefault(); const rect = row.getBoundingClientRect(); openMenu(row, rect.left + 30, rect.top + 20); return;
    }
    if (event.target !== row) return;
    if (event.key === "Enter") {
      event.preventDefault(); const rect = row.getBoundingClientRect(); openMenu(row, rect.left + 30, rect.top + 20);
    } else if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      event.preventDefault(); const visible = rows().filter(item => !item.hidden), index = visible.indexOf(row);
      const next = event.key === "Home" ? 0 : event.key === "End" ? visible.length - 1 : Math.max(0, Math.min(visible.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
      selectRow(visible[next], true);
    }
  });
  menu.addEventListener("click", event => {
    const item = event.target.closest('[role="menuitem"]'), row = menuRow;
    if (!item || !row) return;
    closeMenu();
    if (item.matches("[data-user-delete]")) openDelete(row);
    else if (item.matches("[data-menu-permission]")) togglePermission(row);
    else if (item.matches("[data-menu-uid]")) toggleUid(row);
  });
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); closeMenu(true); return; }
    if (event.key === "Tab") { closeMenu(); return; }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    event.preventDefault(); const items = Array.from(menu.querySelectorAll('[role="menuitem"]')), current = items.indexOf(document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : (current + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[next].focus();
  });
  document.addEventListener("pointerdown", event => { if (!menu.hidden && !menu.contains(event.target) && !event.target.closest("[data-user-menu]")) closeMenu(); });
  window.addEventListener("resize", () => closeMenu());
  window.addEventListener("scroll", () => { if (!menu.hidden) closeMenu(); }, true);
  page.querySelectorAll("[data-sort]").forEach(button => button.addEventListener("click", () => {
    const key = button.dataset.sort;
    sortDirection = sortKey === key ? -sortDirection : 1; sortKey = key;
    const ordered = rows().sort((a, b) => (key === "entry" ? a.dataset[key].localeCompare(b.dataset[key]) : Number(a.dataset[key]) - Number(b.dataset[key])) * sortDirection);
    ordered.forEach(row => list.append(row));
    page.querySelectorAll("[data-sort]").forEach(item => {
      item.closest("th").removeAttribute("aria-sort"); item.querySelector("[data-sort-indicator]").textContent = "";
    });
    button.closest("th").setAttribute("aria-sort", sortDirection === 1 ? "ascending" : "descending");
    button.querySelector("[data-sort-indicator]").textContent = sortDirection === 1 ? "▴" : "▾";
  }));
  cancel.addEventListener("click", () => { if (!deleting) dialog.close(); });
  dialog.addEventListener("cancel", event => { if (deleting) event.preventDefault(); });
  dialog.addEventListener("close", () => { if (opener?.isConnected) opener.focus(); });
  confirm.addEventListener("click", async () => {
    if (!target || deleting) return;
    deleting = true; confirm.disabled = true; cancel.disabled = true; error.hidden = true; confirm.textContent = "削除しています…";
    try {
      const id = Number(target.dataset.userId);
      await api(`/api/v1/admin/users/${id}/card-registration`, "DELETE", { user_id: id, confirmed: true });
      showNotice(`利用者 ${target.dataset.userNumber}（ID：${id}）のカード登録を削除しました。`);
      if (selected === target) selectRow(null);
      target.remove(); target = null; dialog.close(); updateList(); notice.setAttribute("tabindex", "-1"); notice.focus();
    } catch (problem) {
      error.textContent = problem instanceof TypeError ? "削除結果を確認できません。接続を確認して、もう一度『削除する』を押してください。" : problem.message; error.hidden = false;
    } finally { deleting = false; confirm.disabled = false; cancel.disabled = false; confirm.textContent = "削除する"; }
  });
  search.addEventListener("input", () => { closeMenu(); updateList(); });
  filter.addEventListener("change", () => { closeMenu(); updateList(); });
  rows().forEach((row, index) => { row.tabIndex = index ? -1 : 0; });
  updateList();
})();
