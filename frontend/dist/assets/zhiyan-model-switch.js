/* 知言 · AI 模型切换面板（独立挂件）
   原先这两个功能塞在粉桃桌宠的点击菜单里，桌宠一收起/一缩到角落就找不到了。
   现在改到左下角，和主题切换按钮叠成一列，桌面常驻可见。
   —— 只调 /api/qq-target 的两个接口，不碰页面结构。 */
(function () {
  "use strict";
  if (window.__zhiyanModelSwitchLoaded) return;
  window.__zhiyanModelSwitchLoaded = true;

  var API = "/api/qq-target";
  var BOT = "/api/qq-target/bot";
  var PERSONA = "/api/qq-target/persona";
  var KEY = "zhiyan_persona";
  var META = {
    whale: { icon: "🐳", name: "蓝鲸鲸", desc: "温柔鲸鱼人设，群里叫「蓝鲸鲸 / 鲸鲸」即可。" },
    zhiyan: { icon: "🔍", name: "知言·联网", desc: "会联网查资料，群里有「知言」或 @它就会接话。" }
  };

  var current = "whale";
  try { var saved = localStorage.getItem(KEY); if (saved === "whale" || saved === "zhiyan") current = saved; } catch (e) {}

  function css() {
    if (document.getElementById("zy-model-css")) return;
    var st = document.createElement("style");
    st.id = "zy-model-css";
    st.textContent = [
      "#zy-model-switch{position:fixed;left:14px;bottom:70px;z-index:9992;font-family:inherit;",
      "--zy-ms-ink:#7a4f6d;--zy-ms-ink2:#a98bb5;--zy-ms-pink:#ff6fa5;--zy-ms-line:rgba(255,183,213,.9)}",
      "html[data-theme='starry'] #zy-model-switch{--zy-ms-ink:#e6ddff;--zy-ms-ink2:#b9aee8;--zy-ms-line:rgba(170,150,255,.75)}",
      "#zy-model-switch .zy-ms-btn{display:flex;align-items:center;gap:7px;cursor:pointer;border:1px solid var(--zy-ms-line);",
      "background:rgba(255,255,255,.9);-webkit-backdrop-filter:blur(14px) saturate(1.25);backdrop-filter:blur(14px) saturate(1.25);",
      "color:var(--zy-ms-ink);border-radius:999px;padding:8px 14px;font:700 13px/1.2 inherit;min-height:38px;",
      "box-shadow:0 8px 22px rgba(150,90,130,.18);transition:transform .2s cubic-bezier(.34,1.56,.64,1),box-shadow .2s}",
      "#zy-model-switch .zy-ms-btn:hover{transform:translateY(-2px);box-shadow:0 12px 26px rgba(150,90,130,.26)}",
      "#zy-model-switch .zy-ms-btn .zy-ms-caret{font-size:9px;opacity:.6;transition:transform .2s}",
      "#zy-model-switch.open .zy-ms-btn .zy-ms-caret{transform:rotate(180deg)}",
      "#zy-model-switch .zy-ms-panel{position:absolute;left:0;bottom:calc(100% + 10px);width:250px;box-sizing:border-box;",
      "padding:12px;border-radius:18px;border:1px solid rgba(255,255,255,.9);background:rgba(255,255,255,.95);",
      "-webkit-backdrop-filter:blur(18px) saturate(1.3);backdrop-filter:blur(18px) saturate(1.3);",
      "box-shadow:0 18px 44px rgba(120,80,130,.24);opacity:0;transform:translateY(8px) scale(.96);",
      "transform-origin:0 100%;pointer-events:none;transition:.24s cubic-bezier(.22,1,.36,1)}",
      "#zy-model-switch.open .zy-ms-panel{opacity:1;transform:none;pointer-events:auto}",
      "#zy-model-switch .zy-ms-title{font-size:12px;font-weight:800;letter-spacing:.06em;color:var(--zy-ms-ink2);margin:2px 4px 9px}",
      "#zy-model-switch .zy-ms-row{display:flex;gap:7px}",
      "#zy-model-switch .zy-ms-row button{flex:1;cursor:pointer;border:2px solid #ffd3e6;background:#fff5fa;color:#a35b86;",
      "border-radius:13px;padding:9px 4px;font:800 12.5px/1.2 inherit;min-height:40px;transition:all .16s}",
      "#zy-model-switch .zy-ms-row button:hover{border-color:var(--zy-ms-pink);transform:translateY(-1px)}",
      "#zy-model-switch .zy-ms-row button.on{background:linear-gradient(180deg,#ff9ec4,#ff6fa5);color:#fff;",
      "border-color:#ff6fa5;box-shadow:0 6px 16px rgba(255,110,165,.42)}",
      "#zy-model-switch .zy-ms-desc{margin:9px 2px 0;font-size:11px;line-height:1.6;color:var(--zy-ms-ink2)}",
      "#zy-model-switch .zy-ms-sep{height:1px;margin:11px 0 9px;background:rgba(255,183,213,.55)}",
      "#zy-model-switch .zy-ms-link{display:flex;align-items:center;gap:7px;padding:9px 11px;border-radius:12px;",
      "text-decoration:none;font-size:12.5px;font-weight:700;transition:transform .16s}",
      "#zy-model-switch .zy-ms-link:hover{transform:translateX(2px)}",
      "#zy-model-switch .zy-ms-link small{margin-left:auto;font-size:10px;font-weight:500;opacity:.72}",
      "#zy-model-switch .zy-ms-link.whale{background:#eaf8f2;color:#157a5b}",
      "#zy-model-switch .zy-ms-link.zhiyan{background:#eaf2fc;color:#245ea3;margin-top:6px}",
      "#zy-model-switch .zy-ms-status{margin-top:9px;font-size:11.5px;font-weight:700;color:#c94f86;min-height:15px;text-align:center}",
      "@media(max-width:760px){",
      "#zy-model-switch{left:8px;bottom:calc(112px + env(safe-area-inset-bottom,0px))}",
      "#zy-model-switch .zy-ms-btn{padding:6px 12px;font-size:12.5px;min-height:34px}",
      "#zy-model-switch .zy-ms-panel{width:min(250px,calc(100vw - 24px));max-height:52vh;overflow-y:auto}",
      "}"
    ].join("");
    document.head.appendChild(st);
  }

  function build() {
    if (document.getElementById("zy-model-switch")) return;
    css();

    var box = document.createElement("div");
    box.id = "zy-model-switch";
    box.innerHTML =
      '<div class="zy-ms-panel" role="dialog" aria-label="AI 模型设置">' +
        '<div class="zy-ms-title">✦ 切换 AI 模型 ✦</div>' +
        '<div class="zy-ms-row">' +
          '<button type="button" data-persona="whale">🐳 蓝鲸鲸</button>' +
          '<button type="button" data-persona="zhiyan">🔍 知言·联网</button>' +
        '</div>' +
        '<div class="zy-ms-desc"></div>' +
        '<div class="zy-ms-sep"></div>' +
        '<div class="zy-ms-title">💬 接话入口</div>' +
        '<a class="zy-ms-link whale" href="/whale-reply?persona=whale">🐳 鲸鲸接话<small>温柔口吻</small></a>' +
        '<a class="zy-ms-link zhiyan" href="/whale-reply?persona=zhiyan">🔍 知言接话<small>联网更聪明</small></a>' +
        '<div class="zy-ms-status" aria-live="polite"></div>' +
      '</div>' +
      '<button type="button" class="zy-ms-btn" id="zy-ms-toggle" aria-expanded="false">' +
        '🤖 AI 模型 <span class="zy-ms-cur"></span><span class="zy-ms-caret">▲</span>' +
      '</button>';
    document.body.appendChild(box);

    var statusEl = box.querySelector(".zy-ms-status");
    var descEl = box.querySelector(".zy-ms-desc");
    var curEl = box.querySelector(".zy-ms-cur");

    function paint() {
      box.querySelectorAll("button[data-persona]").forEach(function (b) {
        b.classList.toggle("on", b.getAttribute("data-persona") === current);
      });
      var m = META[current] || META.whale;
      descEl.textContent = m.desc;
      curEl.textContent = m.icon + " " + m.name;
      box.title = "当前模型：" + m.name;
    }

    function loadPersona() {
      fetch(API, { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var p = d && d.bot && d.bot.persona;
          if (p === "whale" || p === "zhiyan") {
            current = p;
            try { localStorage.setItem(KEY, p); } catch (e) {}
          }
          paint();
        })
        .catch(function () { paint(); });
    }

    function postBot(enabled, persona, bot) {
      return fetch(BOT, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: enabled,
          probability: bot.probability == null ? 0.08 : bot.probability,
          cooldown: bot.cooldown == null ? 180 : bot.cooldown,
          persona: persona
        })
      }).then(function (r) {
        if (r.ok) return r.json().then(function () { return { ok: true }; });
        return r.text().then(function (t) {
          var m = "";
          try { m = (JSON.parse(t) || {}).detail || ""; } catch (e) { m = t; }
          return { ok: false, status: r.status, detail: String(m).slice(0, 120) };
        });
      });
    }

    function switchTo(persona) {
      if (persona === current) {
        statusEl.textContent = "已经是「" + (META[persona] || META.whale).name + "」啦";
        return;
      }
      statusEl.textContent = "切换中…";
      fetch(PERSONA, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ persona: persona })
      })
        .then(function (r) {
          if (r.status === 404) {   /* 老后端没有单独改人设的接口，退回整包保存 */
            return fetch(API, { credentials: "same-origin" })
              .then(function (g) { return g.json(); })
              .then(function (d) { return postBot(!!((d && d.bot) || {}).enabled, persona, (d && d.bot) || {}); })
              .then(function (res) {
                if (!res.ok) throw new Error(res.detail || ("接口返回 " + res.status));
              });
          }
          if (r.ok) return;
          return r.text().then(function (t) {
            var m = "";
            try { m = (JSON.parse(t) || {}).detail || ""; } catch (e) { m = t; }
            throw new Error(String(m || ("接口返回 " + r.status)).slice(0, 120));
          });
        })
        .then(function () {
          current = persona;
          try { localStorage.setItem(KEY, persona); } catch (e) {}
          paint();
          statusEl.textContent = "已切换到「" + (META[persona] || META.whale).name + "」💗";
        })
        .catch(function (e) {
          statusEl.textContent = "切换失败：" + (e && e.message ? e.message : "请稍后再试");
        });
    }

    function setOpen(on) {
      box.classList.toggle("open", on);
      box.querySelector("#zy-ms-toggle").setAttribute("aria-expanded", on ? "true" : "false");
      if (on) loadPersona();
    }

    box.querySelector("#zy-ms-toggle").addEventListener("click", function (e) {
      e.stopPropagation();
      setOpen(!box.classList.contains("open"));
    });
    box.querySelectorAll("button[data-persona]").forEach(function (b) {
      b.addEventListener("click", function (e) {
        e.stopPropagation();
        switchTo(b.getAttribute("data-persona"));
      });
    });
    document.addEventListener("click", function (e) {
      if (box.classList.contains("open") && !box.contains(e.target)) setOpen(false);
    }, true);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && box.classList.contains("open")) setOpen(false);
    });

    paint();
    loadPersona();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
  else build();
})();
