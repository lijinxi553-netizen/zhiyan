/* 知言 · 右下角折叠浮层
   两个可展开/收起的小按钮：「💬 接话」和「🤖 AI 模型」。
   默认收起；点一个展开、点另一个自动收起，点空白处也会收起。 */
(function () {
  'use strict';
  var API = '/api/qq-target';
  var BOT = '/api/qq-target/bot';
  var KEY = 'zhiyan_persona';
  var current = localStorage.getItem(KEY) || 'whale';

  function css() {
    if (document.getElementById('ps-css')) return;
    var st = document.createElement('style');
    st.id = 'ps-css';
    st.textContent = [
      '#ps-dock{position:fixed;right:18px;bottom:18px;z-index:9999;display:flex;gap:8px;align-items:center;',
      'font:500 13px/1.2 "PingFang SC","Microsoft YaHei",sans-serif}',
      '.ps-wrap{position:relative}',
      '.ps-toggle{display:inline-flex;align-items:center;gap:6px;cursor:pointer;border:1px solid #bfd8f0;background:#fff;',
      'color:#2b5079;border-radius:999px;padding:9px 14px;font:600 13px/1 "PingFang SC","Microsoft YaHei",sans-serif;',
      'box-shadow:0 6px 18px rgba(43,108,176,.18);transition:.18s;white-space:nowrap}',
      '.ps-toggle:hover{border-color:#8ab6e0;background:#f2f7fd}',
      '.ps-toggle.open{background:#2b6cb0;color:#fff;border-color:#2b6cb0;box-shadow:0 6px 18px rgba(43,108,176,.35)}',
      '.ps-toggle .ps-caret{font-size:10px;opacity:.75;display:inline-block;transition:transform .18s}',
      '.ps-toggle.open .ps-caret{transform:rotate(180deg)}',
      '.ps-panel{position:absolute;right:0;bottom:calc(100% + 10px);min-width:198px;background:#fff;border:1px solid #bfd8f0;',
      'border-radius:14px;box-shadow:0 10px 28px rgba(43,108,176,.24);padding:12px;color:#14294a;',
      'opacity:0;transform:translateY(8px) scale(.97);transform-origin:bottom right;pointer-events:none;transition:.18s}',
      '.ps-panel.open{opacity:1;transform:none;pointer-events:auto}',
      '.ps-panel .ps-t{display:flex;align-items:center;gap:6px;margin-bottom:8px;color:#3b6394;font-weight:700;font-size:12px}',
      '.ps-row{display:flex;gap:6px}',
      '.ps-panel button[data-persona]{flex:1;cursor:pointer;border:1px solid #bfd8f0;background:#f2f7fd;color:#3b6394;',
      'border-radius:9px;padding:8px 6px;font:600 12px/1.2 "PingFang SC","Microsoft YaHei",sans-serif;transition:.15s}',
      '.ps-panel button[data-persona]:hover{border-color:#8ab6e0;background:#e6f1fb}',
      '.ps-panel button[data-persona].on{background:#2b6cb0;color:#fff;border-color:#2b6cb0;box-shadow:0 3px 10px rgba(43,108,176,.3)}',
      '.ps-panel .ps-desc{margin-top:8px;font-size:10.5px;line-height:1.5;color:#7a8ca6}',
      '.ps-link{display:flex;align-items:center;gap:8px;padding:9px 10px;border-radius:10px;text-decoration:none;',
      'font:600 12.5px/1.2 "PingFang SC","Microsoft YaHei",sans-serif;transition:.15s}',
      '.ps-link+.ps-link{margin-top:6px}',
      '.ps-link small{margin-left:auto;font:500 10px/1 "PingFang SC","Microsoft YaHei",sans-serif;opacity:.72}',
      '.ps-link.whale{background:#eaf8f2;color:#157a5b}',
      '.ps-link.whale:hover{background:#d9f2e7}',
      '.ps-link.zhiyan{background:#eaf2fc;color:#245ea3}',
      '.ps-link.zhiyan:hover{background:#dbe9fa}',
      '#ps-tip{position:fixed;right:18px;bottom:70px;z-index:10000;background:#2b6cb0;color:#fff;',
      'padding:8px 14px;border-radius:10px;font:500 12px/1.4 "PingFang SC","Microsoft YaHei",sans-serif;',
      'box-shadow:0 6px 18px rgba(43,108,176,.3);opacity:0;transform:translateY(6px);transition:.25s;pointer-events:none}',
      '#ps-tip.show{opacity:1;transform:none}'
    ].join('');
    document.head.appendChild(st);
  }

  function tip(msg) {
    var t = document.getElementById('ps-tip');
    if (!t) { t = document.createElement('div'); t.id = 'ps-tip'; document.body.appendChild(t); }
    t.textContent = msg; t.classList.add('show');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.classList.remove('show'); }, 2200);
  }

  function closeAll(except) {
    document.querySelectorAll('#ps-dock .ps-wrap').forEach(function (w) {
      if (w === except) return;
      var p = w.querySelector('.ps-panel'), b = w.querySelector('.ps-toggle');
      if (p) p.classList.remove('open');
      if (b) b.classList.remove('open');
      if (b) b.setAttribute('aria-expanded', 'false');
    });
  }

  function bindToggle(wrap) {
    var btn = wrap.querySelector('.ps-toggle');
    var panel = wrap.querySelector('.ps-panel');
    if (!btn || !panel) return;
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      var willOpen = !panel.classList.contains('open');
      closeAll(wrap);
      panel.classList.toggle('open', willOpen);
      btn.classList.toggle('open', willOpen);
      btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    });
  }

  function paint(box) {
    var btns = box.querySelectorAll('button[data-persona]');
    btns.forEach(function (b) { b.classList.toggle('on', b.getAttribute('data-persona') === current); });
    var d = box.querySelector('.ps-desc');
    if (d) d.textContent = current === 'zhiyan'
      ? '知言会联网查资料，回答更像豆包式助手。群里叫「知言」或 @它即可。'
      : '蓝鲸鲸保持原版口吻，温柔的鲸鱼人设。群里叫「蓝鲸鲸 / 鲸鲸」即可。';
  }

  function build() {
    if (document.getElementById('ps-dock')) return;
    css();
    var dock = document.createElement('div');
    dock.id = 'ps-dock';
    dock.innerHTML =
      '<div class="ps-wrap" id="ps-reply-wrap">' +
        '<button type="button" class="ps-toggle" aria-expanded="false"><span>💬</span>接话<span class="ps-caret">▲</span></button>' +
        '<div class="ps-panel">' +
          '<div class="ps-t"><span>💬</span>让谁来接话</div>' +
          '<a class="ps-link whale" href="/whale-reply?persona=whale">🐳 鲸鲸接话<small>温柔口吻</small></a>' +
          '<a class="ps-link zhiyan" href="/whale-reply?persona=zhiyan">🔍 知言接话<small>联网更聪明</small></a>' +
        '</div>' +
      '</div>' +
      '<div class="ps-wrap" id="ps-model-wrap">' +
        '<button type="button" class="ps-toggle" aria-expanded="false"><span>🤖</span>AI 模型<span class="ps-caret">▲</span></button>' +
        '<div class="ps-panel" id="ps-box">' +
          '<div class="ps-t"><span>🤖</span>AI 回复模型</div>' +
          '<div class="ps-row">' +
            '<button type="button" data-persona="whale">🐳 蓝鲸鲸</button>' +
            '<button type="button" data-persona="zhiyan">🔍 知言·联网</button>' +
          '</div>' +
          '<div class="ps-desc"></div>' +
        '</div>' +
      '</div>';
    document.body.appendChild(dock);
    dock.querySelectorAll('.ps-wrap').forEach(bindToggle);
    dock.querySelectorAll('button[data-persona]').forEach(function (b) {
      b.addEventListener('click', function (e) {
        e.stopPropagation();
        switchTo(b.getAttribute('data-persona'));
      });
    });
    document.addEventListener('click', function () { closeAll(null); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeAll(null); });
    paint(dock.querySelector('#ps-box'));
  }

  function load() {
    fetch(API, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var p = d && d.bot && d.bot.persona;
        if (p === 'whale' || p === 'zhiyan') { current = p; localStorage.setItem(KEY, p); }
        build(); paint(document.getElementById('ps-box'));
      })
      .catch(function () { build(); });
  }

  function switchTo(persona) {
    if (persona === current) { tip('已经是「' + (persona === 'zhiyan' ? '知言' : '蓝鲸鲸') + '」啦'); return; }
    fetch(API, { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var bot = (d && d.bot) || {};
        var body = {
          enabled: !!bot.enabled,
          probability: bot.probability == null ? 0.08 : bot.probability,
          cooldown: bot.cooldown == null ? 180 : bot.cooldown,
          persona: persona
        };
        return fetch(BOT, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        });
      })
      .then(function (r) {
        if (!r.ok) throw new Error('切换失败');
        return r.json();
      })
      .then(function () {
        current = persona; localStorage.setItem(KEY, persona);
        paint(document.getElementById('ps-box'));
        tip('已切换到「' + (persona === 'zhiyan' ? '知言·联网' : '蓝鲸鲸') + '」');
      })
      .catch(function (e) { tip('切换失败：' + (e && e.message ? e.message : '请稍后再试')); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', load);
  else load();
})();
