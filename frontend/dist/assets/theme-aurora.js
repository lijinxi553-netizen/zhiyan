/* ============================================================
   知言主应用 · 动态背景增强（theme-aurora.js）
   - 星尘粒子画布
   - 背景视差
   - 按钮点击波纹
   - 右下角 🎨 外观面板：自定义背景图 / 景深 / 粒子开关
   状态保存在 localStorage（键 za-theme-v1），刷新与切换路由都不会丢。
   ============================================================ */
(function () {
  'use strict';

  var KEY = 'za-theme-v1';
  var state = { custom: '', particles: true, dim: 0.58, parallax: true };

  try {
    var saved = JSON.parse(localStorage.getItem(KEY) || '{}');
    if (saved && typeof saved === 'object') {
      Object.keys(state).forEach(function (k) { if (saved[k] !== undefined) state[k] = saved[k]; });
    }
  } catch (e) {}

  function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {} }

  var root = document.documentElement;

  function apply() {
    root.style.setProperty('--za-dim', String(state.dim));
    if (state.custom) root.style.setProperty('--za-bg', 'url("' + state.custom + '")');
    else root.style.removeProperty('--za-bg');
    var canvas = document.getElementById('za-particles');
    if (canvas) canvas.style.display = state.particles ? '' : 'none';
  }

  function buildFx() {
    if (document.getElementById('za-fx')) return;
    var fx = document.createElement('div');
    fx.id = 'za-fx';
    fx.innerHTML = '<canvas id="za-particles"></canvas>';
    document.body.appendChild(fx);
    particles(document.getElementById('za-particles'));
  }

  function particles(canvas) {
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext('2d');
    var dots = [], w = 0, h = 0, dpr = Math.min(window.devicePixelRatio || 1, 2);
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    function resize() {
      w = canvas.clientWidth || window.innerWidth;
      h = canvas.clientHeight || window.innerHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var target = Math.max(20, Math.min(54, Math.round((w * h) / 40000)));
      while (dots.length < target) {
        dots.push({
          x: Math.random() * w, y: Math.random() * h,
          vx: (Math.random() - 0.5) * 0.2, vy: (Math.random() - 0.5) * 0.2,
          r: 0.6 + Math.random() * 1.6, p: Math.random() * Math.PI * 2
        });
      }
      dots.length = target;
    }

    function tick(t) {
      requestAnimationFrame(tick);
      if (!state.particles || !w || !h) { return; }
      ctx.clearRect(0, 0, w, h);
      for (var i = 0; i < dots.length; i++) {
        var d = dots[i];
        d.x += d.vx; d.y += d.vy;
        if (d.x < -20) d.x = w + 20; if (d.x > w + 20) d.x = -20;
        if (d.y < -20) d.y = h + 20; if (d.y > h + 20) d.y = -20;
        var tw = 0.45 + 0.55 * Math.abs(Math.sin((t || 0) / 1700 + d.p));
        ctx.beginPath();
        ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(214,208,255,' + (0.26 * tw).toFixed(3) + ')';
        ctx.fill();
      }
    }

    resize();
    window.addEventListener('resize', resize);
    if (reduce) { ctx.clearRect(0, 0, w, h); return; }
    requestAnimationFrame(tick);
  }

  function parallax() {
    var pending = false, tx = 0, ty = 0;
    window.addEventListener('pointermove', function (e) {
      if (!state.parallax) return;
      tx = (e.clientX / window.innerWidth - 0.5) * 22;
      ty = (e.clientY / window.innerHeight - 0.5) * 16;
      if (pending) return;
      pending = true;
      requestAnimationFrame(function () {
        root.style.setProperty('--za-mx', tx.toFixed(1) + 'px');
        root.style.setProperty('--za-my', ty.toFixed(1) + 'px');
        pending = false;
      });
    }, { passive: true });
  }

  function ripple() {
    document.addEventListener('pointerdown', function (e) {
      var el = e.target && e.target.closest && e.target.closest('button');
      if (!el || el.disabled) return;
      var rect = el.getBoundingClientRect();
      var size = Math.max(rect.width, rect.height);
      var span = document.createElement('span');
      span.className = 'za-ripple';
      span.style.width = span.style.height = size + 'px';
      span.style.left = (e.clientX - rect.left - size / 2) + 'px';
      span.style.top = (e.clientY - rect.top - size / 2) + 'px';
      el.appendChild(span);
      setTimeout(function () { span.remove(); }, 620);
    }, { passive: true });
  }

  function panel() {
    if (document.getElementById('za-toggle')) return;

    var toggle = document.createElement('button');
    toggle.id = 'za-toggle';
    toggle.type = 'button';
    toggle.title = '外观 / 动态背景';
    toggle.setAttribute('aria-label', '外观设置');
    toggle.textContent = '🎨';

    var box = document.createElement('div');
    box.id = 'za-panel';
    box.innerHTML = [
      '<h3>外观设置</h3>',
      '<div class="za-row"><span>背景景深</span><input id="za-dim" type="range" min="0.25" max="0.85" step="0.01"></div>',
      '<div class="za-row"><span>星空粒子</span><input id="za-particles-on" type="checkbox"></div>',
      '<div class="za-row"><span>背景视差</span><input id="za-para" type="checkbox"></div>',
      '<div class="za-actions">',
      '<button type="button" id="za-upload">上传背景图</button>',
      '<button type="button" id="za-reset">恢复默认</button>',
      '</div>',
      '<input class="za-file" id="za-file" type="file" accept="image/*">',
      '<div style="margin-top:8px;color:#9da2ca;font-size:11.5px">背景图自动 cover 裁切，适配任意尺寸。</div>'
    ].join('');

    document.body.appendChild(toggle);
    document.body.appendChild(box);

    toggle.addEventListener('click', function () { box.classList.toggle('open'); });

    var dim = box.querySelector('#za-dim');
    dim.value = state.dim;
    dim.addEventListener('input', function () { state.dim = parseFloat(dim.value) || .58; apply(); save(); });

    var parts = box.querySelector('#za-particles-on');
    parts.checked = !!state.particles;
    parts.addEventListener('change', function () { state.particles = parts.checked; apply(); save(); });

    var para = box.querySelector('#za-para');
    para.checked = !!state.parallax;
    para.addEventListener('change', function () { state.parallax = para.checked; save(); });

    var file = box.querySelector('#za-file');
    box.querySelector('#za-upload').addEventListener('click', function () { file.click(); });
    file.addEventListener('change', function () {
      var f = file.files && file.files[0];
      if (!f) return;
      var reader = new FileReader();
      reader.onload = function () { state.custom = String(reader.result || ''); apply(); save(); };
      reader.readAsDataURL(f);
    });

    box.querySelector('#za-reset').addEventListener('click', function () {
      state = { custom: '', particles: true, dim: 0.58, parallax: true };
      dim.value = state.dim; parts.checked = true; para.checked = true;
      apply(); save();
    });
  }

  function boot() {
    buildFx();
    parallax();
    ripple();
    panel();
    apply();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
