(() => {
  "use strict";
  const panel = document.getElementById("remote-registration");
  if (!panel) return;
  const usage = panel.dataset.purpose === "usage";
  const select = document.getElementById("registration-unit");
  const start = document.getElementById("registration-start");
  const refresh = document.getElementById("registration-refresh");
  const cancel = document.getElementById("registration-cancel");
  const release = document.getElementById("registration-release");
  const status = document.getElementById("registration-status");
  const base = usage ? "/api/v1/card-lookup" : "/api/v1/card-registration";
  const key = usage ? "oiteru-usage" : "oiteru-registration";
  const label = usage ? "利用状況を確認" : "登録する";
  let requestId = sessionStorage.getItem(`${key}-request`);
  let requestUnit = sessionStorage.getItem(`${key}-unit`);
  let timer, busy = false;
  const messages = {
    UNIT_BUSY: "このリーダーでは別の登録・確認が進んでいます。終了してからお試しください。",
    UNIT_UNAVAILABLE: "子機の接続または対応状況を確認してください。学生証はまだかざさないでください。",
    DISPENSE_PENDING: "この子機に処理中・結果未確認の排出があります。管理者に確認してください。",
    REQUEST_NOT_FOUND: "待機状態を確認できません。学生証を離して、状態を再確認してください。",
    CSRF_FAILED: "画面の有効期限が切れました。学生証を離してページを開き直してください。"
  };
  function remember() {
    sessionStorage.setItem(`${key}-request`, requestId);
    sessionStorage.setItem(`${key}-unit`, requestUnit);
  }
  function forget() {
    requestId = null; requestUnit = null;
    sessionStorage.removeItem(`${key}-request`);
    sessionStorage.removeItem(`${key}-unit`);
  }
  async function api(path, body) {
    const options = { credentials: "same-origin", cache: "no-store" };
    if (body) Object.assign(options, {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": panel.dataset.csrf },
      body: JSON.stringify(body)
    });
    const response = await fetch(path, options);
    let json;
    try { json = await response.json(); }
    catch { throw new Error("応答を確認できません。学生証を離し、待機状態を再確認してください。"); }
    if (!response.ok || !json.success) {
      const error = new Error(messages[json.error?.code] || "通信を確認できません。学生証を離し、待機状態を再確認してください。");
      error.httpStatus = response.status;
      throw error;
    }
    return json.data;
  }
  function instruction() {
    document.getElementById("reader-instruction").textContent = select.value === "__local__"
      ? "親機PCのUSBリーダーを使います。学生証を置いてからボタンを押してください。子機のリーダーにはかざさないでください。"
      : "選んだ子機のリーダーを使います。学生証をかざす前に、必ず待機開始の表示を確認してください。";
  }
  function showUsage(result) {
    if (!usage) return;
    const details = document.getElementById("usage-details");
    details.hidden = !result;
    if (!result) return;
    document.getElementById("usage-not-registered").hidden = result.registered;
    document.getElementById("usage-values").hidden = !result.registered;
    document.getElementById("usage-allow").textContent = result.registered ? (result.allow ? "利用許可あり" : "利用停止中") : "";
    document.getElementById("usage-stock").textContent = result.registered ? `${result.stock} 回` : "";
    document.getElementById("usage-total").textContent = result.registered ? `${result.total} 回` : "";
    document.getElementById("usage-entry").textContent = result.registered ? result.entry : "";
  }
  function display(data) {
    const waiting = data.status === "waiting";
    if (Array.from(select.options).some(option => option.value === data.unit_name)) select.value = data.unit_name;
    select.disabled = !data.released;
    start.disabled = !data.released || !select.value;
    refresh.disabled = !data.released;
    cancel.hidden = !waiting;
    release.hidden = waiting || data.released;
    start.textContent = label;
    if (waiting) {
      status.textContent = `${data.unit_name} に学生証をかざしてください。残り${data.seconds_remaining}秒。用品は排出しません。`;
    } else if (data.status === "completed") {
      if (usage) status.textContent = data.usage
        ? "利用状況を確認しました。学生証を離してください。用品は排出していません。"
        : "結果の表示期限が切れました。学生証を離して確認を終了してください。";
      else status.textContent = data.result_code === "ALREADY_REGISTERED"
        ? "この学生証は登録済みです。学生証を離してください。利用枠は変更していません。"
        : "学生証の登録が完了しました。学生証を離してください。用品は排出していません。";
    } else status.textContent = "読み取り待機を終了しました。学生証を離してください。次回のタッチが安全確認だけで終わる場合があります。";
    showUsage(data.usage);
    if (data.released) {
      status.textContent += " 通常利用へ戻りました。";
      forget();
    }
    instruction();
  }
  async function poll() {
    clearTimeout(timer);
    if (!requestId) return;
    const pollingId = requestId;
    try {
      const data = await api(`${base}/${pollingId}`);
      if (requestId === pollingId) display(data);
    } catch (error) {
      status.textContent = error.message;
      showUsage(null);
      start.disabled = false; start.textContent = "待機状態を再確認";
    }
    if (requestId) timer = setTimeout(poll, 1500);
  }
  async function loadUnits() {
    refresh.disabled = true; start.disabled = true;
    try {
      const data = await api(`${base}/units`);
      const previous = select.value;
      select.replaceChildren(new Option("リーダーを選択", ""));
      for (const unit of data.units) select.append(new Option(`${unit.name} のリーダー`, unit.name));
      if (panel.dataset.localReader === "1") select.append(new Option("親機PCのUSBリーダー", "__local__"));
      const preferred = requestUnit || previous || data.units[0]?.name;
      if (Array.from(select.options).some(option => option.value === preferred)) select.value = preferred;
      start.disabled = !select.value || !!requestId;
      if (!data.units.length) status.textContent = "対応する子機が接続されていません。子機の起動・ネット接続・親機管理モードを確認してください。";
      else if (!requestId) status.textContent = "学生証はまだかざさず、ボタンを押して待機を開始してください。";
      instruction();
    } catch (error) { status.textContent = error.message; }
    refresh.disabled = !!requestId;
  }
  async function readLocal() {
    status.textContent = "親機PCのUSBリーダーから読み取っています。学生証を置いたままお待ちください。";
    if (!usage) { document.getElementById("local-card-form").submit(); return; }
    const response = await fetch("/api/read_card", { credentials: "same-origin", cache: "no-store" });
    const data = await response.json();
    if (!response.ok || !data.success || !data.card_id) throw new Error(response.status === 408
      ? "親機PCのリーダーで学生証を読み取れませんでした。置き直してお試しください。"
      : "親機PCのリーダーに接続できません。使用するリーダーを確認してください。");
    document.getElementById("local-card-id").value = data.card_id;
    document.getElementById("local-card-form").submit();
  }
  start.addEventListener("click", async () => {
    if (busy || (!select.value && !requestId)) return;
    busy = true; start.disabled = true; select.disabled = true; refresh.disabled = true;
    showUsage(null);
    try {
      if (select.value === "__local__" && !requestId) { await readLocal(); return; }
      requestId ||= Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, "0")).join("");
      requestUnit ||= select.value;
      remember();
      display(await api(base, { unit_name: requestUnit, request_id: requestId }));
      await poll();
    } catch (error) {
      status.textContent = error instanceof TypeError ? "通信できません。学生証を離してから状態を再確認してください。" : error.message;
      if (!requestId || (error.httpStatus && error.httpStatus < 500)) {
        forget(); select.disabled = false; refresh.disabled = false; start.disabled = !select.value;
      } else {
        start.disabled = false; start.textContent = "待機状態を再確認";
        timer = setTimeout(poll, 1500);
      }
    } finally { busy = false; }
  });
  for (const [button, action] of [[cancel, "cancel"], [release, "release"]]) {
    button.addEventListener("click", async () => {
      if (busy || !requestId) return;
      busy = true; button.disabled = true; clearTimeout(timer);
      try { display(await api(`${base}/${requestId}`, { action })); }
      catch (error) { status.textContent = error.message; }
      finally { busy = false; button.disabled = false; if (requestId) timer = setTimeout(poll, 1500); }
    });
  }
  refresh.addEventListener("click", loadUnits);
  select.addEventListener("change", () => { start.disabled = !select.value || !!requestId; instruction(); });
  loadUnits().then(() => { if (requestId) { select.disabled = true; start.disabled = true; poll(); } });
})();
