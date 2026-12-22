/* 知言 · 顶部栏「语音/文字」角色切换按钮（独立脚本，不动主打包文件）
   在 .topbar 的 .top-actions 里注入两个按钮：知言、蓝鲸鲸。
   每个按钮显示该角色当前是「文字」还是「语音」，点击即时切换。
   只调 /api/companion/voice-settings。 */
(function () {
  "use strict";
  if (window.__zhiyanTopbarVoiceLoaded) return;
  window.__zhiyanTopbarVoiceLoaded = true;

  var API = "/api/companion/voice-settings";
  var ROLES = [
    { key: "zhiyan_on", name: "知言", ico: "🔍", voiceOn: "语音", voiceOff: "文字" },
    { key: "whale_on",  name: "蓝鲸鲸", ico: "🐳", voiceOn: "语音", voiceOff: "文字" }
  ];
  var state = { zhiyan_on: false, whale_on: false, available: true };

  function css() {
    if (document.getElementById("zy-topvoice-css")) return;
    var st = document.createElement("style");
    st.id = "zy-topvoice-css";
    st.textContent = [
      ".ztv-btn{display:inline-flex;align-items:center;gap:5px;height:32px;padding:0 10px;box-sizing:border-box;",
      "border:1px solid rgba(255,183,213,.75);border-radius:999px;background:rgba(255,255,255,.86);",
      "-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);color:#a35b86;cursor:pointer;",
      "font:700 12px/1 inherit;white-space:nowrap;transition:all .18s;user-select:none}",
      ".ztv-btn:hover{transform:translateY(-1px);box-shadow:0 5px 14px rgba(255,110,165,.28)}",
      ".ztv-btn .ztv-ico{font-size:14px;line-height:1}",
      ".ztv-btn .ztv-mode{font-size:11px;font-weight:800;padding:2px 6px;border-radius:999px;",
      "background:#f0f1f2;color:#8b9890;transition:all .18s}",
      ".ztv-btn.on{background:linear-gradient(180deg,#ff9ec4,#ff6fa5);border-color:#ff6fa5;color:#fff;",
      "box-shadow:0 5px 14px rgba(255,110,165,.34)}",
      ".ztv-btn.on .ztv-mode{background:rgba(255,255,255,.28);color:#fff}",
      "html[data-theme='starry'] .ztv-btn{border-color:rgba(170,150,255,.7);background:rgba(40,34,64,.6);color:#d8cff5}",
      "html[data-theme='starry'] .ztv-btn.on{background:linear-gradient(180deg,#9b7bea,#7257d6);border-color:#9b7bea;color:#fff}",
      "html[data-theme='starry'] .ztv-btn .ztv-mode{background:rgba(255,255,255,.1);color:#b9aee8}",
      "html[data-theme='starry'] .ztv-btn.on .ztv-mode{background:rgba(255,255,255,.25);color:#fff}",
      ".ztv-toast{position:fixed;top:70px;left:50%;transform:translateX(-50%) translateY(-8px);z-index:10000;",
      "padding:9px 16px;border-radius:12px;background:rgba(40,34,48,.92);color:#fff;font:700 13px/1.4 inherit;",
      "box-shadow:0 10px 30px rgba(0,0,0,.22);opacity:0;pointer-events:none;transition:.24s;max-width:86vw;text-align:center}",
      ".ztv-toast.show{opacity:1;transform:translateX(-50%) translateY(0)}",
      "@media(max-width:760px){.ztv-btn{padding:0 7px;gap:3px}.ztv-btn .ztv-name{display:none}.ztv-btn .ztv-mode{font-size:10px;padding:2px 4px}}"
    ].join("");
    document.head.appendChild(st);
  }

  function toast(msg) {
    var el = document.getElementById("ztv-toast");
    if (!el) {
      el = document.createElement("div"); el.id = "ztv-toast"; el.className = "ztv-toast";
      document.body.appendChild(el);
    }
    el.textContent = msg; el.classList.add("show");
    clearTimeout(el._t); el._t = setTimeout(function () { el.classList.remove("show"); }, 1800);
  }

  function paint() {
    ROLES.forEach(function (r) {
      var b = document.getElementById("ztv-btn-" + r.key);
      if (!b) return;
      var on = !!state[r.key];
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.querySelector(".ztv-mode").textContent = on ? r.voiceOn : r.voiceOff;
      b.title = (r.name + "：" + (on ? "语音回复，点击切为文字" : "文字回复，点击切为语音"));
    });
  }

  function load() {
    return fetch(API, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        state.zhiyan_on = !!d.zhiyan_on; state.whale_on = !!d.whale_on;
        state.available = d.available !== false;
        paint();
      }).catch(function () { /* 静默：顶部按钮不阻塞页面 */ });
  }

  function toggle(r) {
    var next = !state[r.key];
    state[r.key] = next; paint(); // 乐观更新
    var payload = { [r.key]: next };
    if (next) payload.mode = "auto"; // 单独开语音时确保每条都发
    fetch(API, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (resp) {
      if (!resp.ok) throw new Error("保存失败");
      return resp.json();
    }).then(function (d) {
      // 用服务端返回的真实状态校正（总开关联动等）
      if (typeof d.zhiyan_on === "boolean") state.zhiyan_on = d.zhiyan_on;
      if (typeof d.whale_on === "boolean") state.whale_on = d.whale_on;
      paint();
      // 同步左下角挂件状态
      window.dispatchEvent(new CustomEvent("zy-voice-state-change", { detail: {
        zhiyan_on: state.zhiyan_on, whale_on: state.whale_on, enabled: state.zhiyan_on || state.whale_on
      }}));
      if (!state.available) toast("语音依赖未安装，仅显示状态");
      else toast(r.name + " 已切换为" + (next ? "语音回复 🔊" : "文字回复 📄"));
    }).catch(function (e) {
      state[r.key] = !next; paint(); toast("切换失败：" + e.message);
    });
  }

  function inject() {
    var host = document.querySelector(".top-actions");
    if (!host) return false;
    if (document.getElementById("ztv-btn-zhiyan_on")) return true; // 已注入
    ROLES.forEach(function (r) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "ztv-btn"; b.id = "ztv-btn-" + r.key;
      b.innerHTML = '<span class="ztv-ico">' + r.ico + '</span>' +
                    '<span class="ztv-name">' + r.name + '</span>' +
                    '<span class="ztv-mode">' + r.voiceOff + '</span>';
      b.addEventListener("click", function (e) { e.stopPropagation(); toggle(r); });
      host.insertBefore(b, host.firstChild);
    });
    paint();
    return true;
  }

  function boot() {
    css();
    if (!inject()) {
      // Vue 异步渲染：监听 DOM 变化直到 top-actions 出现
      var ob = new MutationObserver(function () {
        if (inject()) ob.disconnect();
      });
      ob.observe(document.body, { childList: true, subtree: true });
    }
    load();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
