/* ============================================================================
   知言 · 星尘主题装饰层（Stardust FX）
   只做三件事：星屑、首屏过场、浏览器主题色。
   不接触任何业务 DOM / 事件 / 接口，出错也只会静默跳过。
   ============================================================================ */
(function () {
  'use strict';

  var doc = document;
  var root = doc.documentElement;

  function motionReduced() {
    try {
      if (root.getAttribute('data-motion') === 'reduced') return true;
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (e) {
      return false;
    }
  }

  /* ---- 1. 浏览器 UI 配色（地址栏 / 状态栏） ---- */
  function paintMeta() {
    var tc = doc.querySelector('meta[name="theme-color"]');
    if (tc) tc.setAttribute('content', '#060312');
    var cs = doc.querySelector('meta[name="color-scheme"]');
    if (cs) cs.setAttribute('content', 'dark');
    var sb = doc.querySelector('meta[name="apple-mobile-web-app-status-bar-style"]');
    if (sb) sb.setAttribute('content', 'black-translucent');
    if (root.style) {
      root.style.setProperty('--sd-ready', '1');
    }
  }

  /* ---- 2. 星屑 ---- */
  function buildStars() {
    if (doc.querySelector('.sd-stars')) return;
    var layer = doc.createElement('div');
    layer.className = 'sd-stars';
    layer.setAttribute('aria-hidden', 'true');

    var count = window.innerWidth < 760 ? 46 : 96;
    var frag = doc.createDocumentFragment();
    for (var i = 0; i < count; i++) {
      var s = doc.createElement('i');
      var size = (Math.random() * 2.2 + 1).toFixed(2);
      s.style.left = (Math.random() * 100).toFixed(2) + '%';
      s.style.top = (Math.random() * 100).toFixed(2) + '%';
      s.style.setProperty('--s', size + 'px');
      s.style.setProperty('--lo', (Math.random() * 0.2 + 0.06).toFixed(2));
      s.style.setProperty('--sc', (Math.random() * 1.4 + 1.2).toFixed(2));
      s.style.setProperty('--dur', (Math.random() * 4 + 3).toFixed(2) + 's');
      s.style.setProperty('--dl', (-Math.random() * 6).toFixed(2) + 's');
      frag.appendChild(s);
    }
    layer.appendChild(frag);
    doc.body.insertBefore(layer, doc.body.firstChild);
  }

  /* ---- 3. 首屏过场（每次会话一次，1.1s 后自动消失） ---- */
  function buildSplash() {
    var KEY = 'sd_splash_seen';
    var seen = false;
    try { seen = sessionStorage.getItem(KEY) === '1'; } catch (e) { seen = false; }
    if (seen || motionReduced()) return;

    var el = doc.createElement('div');
    el.className = 'sd-splash';
    el.setAttribute('aria-hidden', 'true');
    el.innerHTML =
      '<div class="sd-splash-orbit"><span></span><span></span><span></span></div>' +
      '<div class="sd-splash-name">ZHIYAN</div>' +
      '<div class="sd-splash-tag">星尘</div>';

    var done = false;
    function hide() {
      if (done) return;
      done = true;
      el.classList.add('hide');
      setTimeout(function () {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 800);
    }

    doc.body.appendChild(el);
    try { sessionStorage.setItem(KEY, '1'); } catch (e) { /* 忽略隐私模式 */ }
    setTimeout(hide, 1100);
    /* 兜底：任何异常都要把界面还给用户 */
    setTimeout(hide, 2600);
    el.addEventListener('click', hide);
  }

  function boot() {
    try { paintMeta(); } catch (e) { }
    try { buildStars(); } catch (e) { }
    try { buildSplash(); } catch (e) { }
  }

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
