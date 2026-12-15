/* 知言 · AI 模型切换浮层（独立注入，不改 Vue 编译产物）
   蓝鲸鲸 = 原版人格口吻；知言·联网 = 豆包式助手 + 联网搜索。 */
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
      '#ps-box{position:fixed;right:18px;bottom:74px;z-index:9998;background:#fff;border:1px solid #bfd8f0;',
      'border-radius:14px;box-shadow:0 8px 26px rgba(43,108,176,.22);padding:10px 12px 11px;',
      'font:500 12px/1.4 "PingFang SC","Microsoft YaHei",sans-serif;color:#14294a;min-width:186px}',
      '#ps-box .ps-t{display:flex;align-items:center;gap:6px;margin-bottom:8px;color:#3b6394;font-weight:700}',
      '#ps-box .ps-t b{font-size:12px}',
      '#ps-row{display:flex;gap:6px}',
      '#ps-box button{flex:1;cursor:pointer;border:1px solid #bfd8f0;background:#f2f7fd;color:#3b6394;',
      'border-radius:9px;padding:8px 6px;font:600 12px/1.2 "PingFang SC","Microsoft YaHei",sans-serif;transition:.15s}',
      '#ps-box button:hover{border-color:#8ab6e0;background:#e6f1fb}',
      '#ps-box button.on{background:#2b6cb0;color:#fff;border-color:#2b6cb0;box-shadow:0 3px 10px rgba(43,108,176,.3)}',
      '#ps-box .ps-desc{margin-top:7px;font-size:10.5px;line-height:1.5;color:#7a8ca6}',
      '#ps-tip{position:fixed;right:18px;bottom:214px;z-index:10000;background:#2b6cb0;color:#fff;',
      'padding:8px 14px;border-radius:10px;font:500 12px/1.4 "PingFang SC","Microsoft YaHei",sans-serif;',
      'box-shadow:0 6px 18px rgba(43,108,176,.3);opacity:0;transform:translateY(6px);transition:.25s;pointer-events:none}',
      '#ps-tip.show{opacity:1;transform:none}'
    ].join('');
    document.head.appendChild(st);
  }

  function tip(msg) {
    var t = document.getElementById('ps-tip');
    if (!t) {
      t = document.createElement('div'); t.id = 'ps-tip'; document.body.appendChild(t);
    }
    t.textContent = msg; t.classList.add('show');
    clearTimeout(t._timer);
    t._timer = setTimeout(function () { t.classList.remove('show'); }, 2200);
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
    if (document.getElementById('ps-box')) return;
    css();
    var box = document.createElement('div');
    box.id = 'ps-box';
    box.innerHTML =
      '<div class="ps-t"><span>🤖</span><b>AI 回复模型</b></div>' +
      '<div id="ps-row">' +
      '<button type="button" data-persona="whale">🐳 蓝鲸鲸</button>' +
      '<button type="button" data-persona="zhiyan">🔍 知言·联网</button>' +
      '</div><div class="ps-desc"></div>';
    document.body.appendChild(box);
    box.querySelectorAll('button[data-persona]').forEach(function (b) {
      b.addEventListener('click', function () { switchTo(b.getAttribute('data-persona')); });
    });
    paint(box);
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
