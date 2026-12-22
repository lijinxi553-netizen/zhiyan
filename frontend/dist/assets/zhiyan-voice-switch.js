/* 知言 · 语音/文字切换挂件（左下角常驻，独立脚本，不改动主打包文件）
   - 全局：📄 文字回复 / 🔊 语音回复 一键切换（语音 = 两个角色每条都发）
   - 单独：知言、蓝鲸鲸各自可覆盖全局设置
   - 试听：用知言/蓝鲸鲸各自音色合成一小段，浏览器直接播放
   只调 /api/companion/voice-settings 和 /api/companion/voice-test。 */
(function () {
  "use strict";
  if (window.__zhiyanVoiceSwitchLoaded) return;
  window.__zhiyanVoiceSwitchLoaded = true;

  var GET = "/api/companion/voice-settings";
  var POST = "/api/companion/voice-settings";
  var TEST = "/api/companion/voice-test";

  function css() {
    if (document.getElementById("zy-voice-css")) return;
    var st = document.createElement("style");
    st.id = "zy-voice-css";
    st.textContent = [
      "#zy-voice-switch{position:fixed;left:14px;bottom:118px;z-index:9991;font-family:inherit;",
      "--zyv-ink:#7a4f6d;--zyv-ink2:#a98bb5;--zyv-pink:#ff6fa5;--zyv-line:rgba(255,183,213,.9)}",
      "html[data-theme='starry'] #zy-voice-switch{--zyv-ink:#e6ddff;--zyv-ink2:#b9aee8;--zyv-line:rgba(170,150,255,.75)}",
      "#zy-voice-switch .zyv-btn{display:flex;align-items:center;gap:7px;cursor:pointer;border:1px solid var(--zyv-line);",
      "background:rgba(255,255,255,.9);-webkit-backdrop-filter:blur(14px) saturate(1.25);backdrop-filter:blur(14px) saturate(1.25);",
      "color:var(--zyv-ink);border-radius:999px;padding:8px 14px;font:700 13px/1.2 inherit;min-height:38px;",
      "box-shadow:0 8px 22px rgba(150,90,130,.18);transition:transform .2s cubic-bezier(.34,1.56,.64,1),box-shadow .2s}",
      "#zy-voice-switch .zyv-btn:hover{transform:translateY(-2px);box-shadow:0 12px 26px rgba(150,90,130,.26)}",
      "#zy-voice-switch .zyv-btn .zyv-caret{font-size:9px;opacity:.6;transition:transform .2s}",
      "#zy-voice-switch.open .zyv-btn .zyv-caret{transform:rotate(180deg)}",
      "#zy-voice-switch .zyv-panel{position:absolute;left:0;bottom:calc(100% + 10px);width:262px;box-sizing:border-box;",
      "padding:13px;border-radius:18px;border:1px solid rgba(255,255,255,.9);background:rgba(255,255,255,.96);",
      "-webkit-backdrop-filter:blur(18px) saturate(1.3);backdrop-filter:blur(18px) saturate(1.3);",
      "box-shadow:0 18px 44px rgba(120,80,130,.24);opacity:0;transform:translateY(8px) scale(.96);",
      "transform-origin:0 100%;pointer-events:none;transition:.24s cubic-bezier(.22,1,.36,1)}",
      "#zy-voice-switch.open .zyv-panel{opacity:1;transform:none;pointer-events:auto}",
      "#zy-voice-switch .zyv-title{font-size:12px;font-weight:800;letter-spacing:.05em;color:var(--zyv-ink2);margin:2px 3px 9px}",
      "#zy-voice-switch .zyv-hint{font-size:10.5px;font-weight:500;color:var(--zyv-ink2);margin:4px 4px 0;line-height:1.5}",
      "#zy-voice-switch .zyv-seg{display:flex;gap:6px;margin:2px 2px 4px}",
      "#zy-voice-switch .zyv-seg button{flex:1;cursor:pointer;border:2px solid #ffd3e6;background:#fff5fa;color:#a35b86;",
      "border-radius:12px;padding:8px 4px;font:800 12px/1.2 inherit;min-height:38px;transition:all .16s}",
      "#zy-voice-switch .zyv-seg button.on{background:linear-gradient(180deg,#ff9ec4,#ff6fa5);color:#fff;border-color:#ff6fa5;",
      "box-shadow:0 5px 14px rgba(255,110,165,.42)}",
      "html[data-theme='starry'] #zy-voice-switch .zyv-seg button{border-color:rgba(170,150,255,.6);background:rgba(70,60,110,.35);color:#d8cff5}",
      "html[data-theme='starry'] #zy-voice-switch .zyv-seg button.on{background:linear-gradient(180deg,#9b7bea,#7257d6);border-color:#9b7bea;color:#fff}",
      "#zy-voice-switch .zyv-sep{height:1px;margin:11px 0 9px;background:rgba(255,183,213,.55)}",
      "#zy-voice-switch .zyv-try{display:flex;gap:6px;margin:2px 2px 0}",
      "#zy-voice-switch .zyv-try button{flex:1;cursor:pointer;border:1px solid #ffd3e6;background:#fff;color:#a35b86;",
      "border-radius:10px;padding:7px 4px;font:700 12px/1.2 inherit;transition:all .15s}",
      "#zy-voice-switch .zyv-try button:hover{background:#fff5fa;border-color:var(--zyv-pink)}",
      "#zy-voice-switch .zyv-status{margin-top:9px;font-size:11px;font-weight:700;color:#c94f86;min-height:15px;text-align:center;line-height:1.5}",
      "#zy-voice-switch .zyv-status.err{color:#c0392b}",
      "@media(max-width:760px){",
      "#zy-voice-switch{left:8px;bottom:calc(160px + env(safe-area-inset-bottom,0px))}",
      "#zy-voice-switch .zyv-panel{width:min(262px,calc(100vw - 24px));max-height:54vh;overflow-y:auto}",
      "}"
    ].join("");
    document.head.appendChild(st);
  }

  function status(msg, err) {
    var el = document.getElementById("zyv-status");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("err", !!err);
  }

  function build() {
    if (document.getElementById("zy-voice-switch")) return;
    css();
    var box = document.createElement("div");
    box.id = "zy-voice-switch";
    box.innerHTML =
      '<div class="zyv-panel" role="dialog" aria-label="语音回复设置">' +
        '<div class="zyv-title">🔊 回复方式</div>' +
        '<div class="zyv-seg">' +
          '<button type="button" data-global="text">📄 文字回复</button>' +
          '<button type="button" data-global="voice">🔊 语音回复</button>' +
        '</div>' +
        '<div class="zyv-hint">一键切换全局：语音 = 两个角色都发语音</div>' +
        '<div class="zyv-sep"></div>' +
        '<div class="zyv-title">单独设置（覆盖全局）</div>' +
        '<div class="zyv-seg">' +
          '<button type="button" data-role="zhiyan_on">🔍 知言</button>' +
          '<button type="button" data-role="whale_on">🐳 蓝鲸鲸</button>' +
        '</div>' +
        '<div class="zyv-hint">点按钮单独切换某角色的文字 / 语音，也可在页面顶部切换</div>' +
        '<div class="zyv-sep"></div>' +
        '<div class="zyv-title">🎧 试听音色</div>' +
        '<div class="zyv-try">' +
          '<button type="button" data-try="zhiyan">🔍 知言</button>' +
          '<button type="button" data-try="whale">🐳 蓝鲸鲸</button>' +
        '</div>' +
        '<div class="zyv-status" id="zyv-status" aria-live="polite"></div>' +
      '</div>' +
      '<button type="button" class="zyv-btn" id="zyv-toggle" aria-expanded="false">' +
        '🔊 语音 <span class="zyv-caret">▲</span>' +
      '</button>';
    document.body.appendChild(box);

    var toggle = box.querySelector("#zyv-toggle");
    var globalBtns = box.querySelectorAll("button[data-global]");
    var roleBtns = box.querySelectorAll("button[data-role]");

    toggle.addEventListener("click", function (e) {
      e.stopPropagation();
      var open = !box.classList.contains("open");
      box.classList.toggle("open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("click", function (e) {
      if (!box.contains(e.target)) { box.classList.remove("open"); toggle.setAttribute("aria-expanded", "false"); }
    });

    function paintGlobal(d) {
      var on = !!d.enabled;
      globalBtns.forEach(function (b) {
        var isVoice = b.getAttribute("data-global") === "voice";
        b.classList.toggle("on", isVoice === on);
      });
    }

    function paintRoles(d) {
      roleBtns.forEach(function (b) {
        var key = b.getAttribute("data-role");
        var on = !!d[key];
        b.classList.toggle("on", on);
        b.textContent = (key === "zhiyan_on" ? "🔍 知言" : "🐳 蓝鲸鲸") + (on ? " 🔊" : " 📄");
      });
    }

    function syncAll(d) {
      if (!d) return;
      paintGlobal(d);
      paintRoles(d);
    }
    // 顶部按钮切换后，通知挂件刷新状态
    window.addEventListener("zy-voice-state-change", function (e) { syncAll(e.detail); });

    function post(cfg) {
      return fetch(POST, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(cfg)
      }).then(function (r) { if (!r.ok) throw new Error("保存失败"); return r.json(); });
    }

    function load() {
      fetch(GET, { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          syncAll(d);
          if (!d.available) status("语音依赖未安装，请联系管理员", true);
        })
        .catch(function () { status("读取设置失败", true); });
    }

    globalBtns.forEach(function (b) {
      b.addEventListener("click", function () {
        var g = b.getAttribute("data-global");
        var cfg = g === "voice" ? { enabled: true, mode: "auto" } : { enabled: false };
        post(cfg).then(function (d) {
          syncAll(d);
          status(g === "voice" ? "已切换为语音回复 🔊" : "已切换为文字回复 📄");
          window.dispatchEvent(new CustomEvent("zy-voice-state-change", { detail: d }));
        }).catch(function (e) { status(e.message, true); });
      });
    });

    roleBtns.forEach(function (b) {
      b.addEventListener("click", function () {
        var key = b.getAttribute("data-role");
        var next = !b.classList.contains("on");
        var cfg = { [key]: next };
        if (next) cfg.mode = "auto"; // 单独开语音时确保每条都发
        post(cfg).then(function (d) {
          syncAll(d);
          status((key === "zhiyan_on" ? "知言" : "蓝鲸鲸") + (next ? " 已开语音" : " 已切文字"));
          window.dispatchEvent(new CustomEvent("zy-voice-state-change", { detail: d }));
        }).catch(function (e) { status(e.message, true); });
      });
    });

    box.querySelectorAll("button[data-try]").forEach(function (b) {
      b.addEventListener("click", function () {
        var persona = b.getAttribute("data-try");
        var old = b.textContent; b.textContent = "合成中…";
        fetch(TEST, {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ persona: persona, text: persona === "whale" ? "哼哼，本鲸鱼来啦，今天也要开心呀。" : "你好呀，我是知言，很高兴认识你。" })
        }).then(function (r) { if (!r.ok) throw new Error("试听失败"); return r.json(); })
          .then(function (d) {
            var audio = new Audio("data:audio/silk;base64," + d.audio);
            audio.play().catch(function () { status("浏览器不支持直接播放 silk，可到群里听实际效果"); });
            status("正在播放" + (persona === "whale" ? "蓝鲸鲸" : "知言") + "音色");
          })
          .catch(function (e) { status(e.message, true); })
          .finally(function () { b.textContent = old; });
      });
    });

    load();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
  else build();
})();
