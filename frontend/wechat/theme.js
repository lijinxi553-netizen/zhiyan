/* ============================================================
   知言 · 微信自动化 动态主题脚本（theme.js）
   - 注入光斑 + 粒子层（#zy-fx）
   - 鼠标视差（改写 --mx / --my，配合背景图的 Ken Burns）
   - 按钮点击波纹
   - 外观面板：4 套配色 + 自定义背景图 + 粒子开关 + 景深滑杆
   全部状态存 localStorage，刷新后仍然生效。
   ============================================================ */
(function () {
  'use strict';

  var KEY = 'zy-wechat-theme-v1';
  var PRESETS = {
    aurora: { label: '极光紫', a: '154,139,255', b: '240,171,252', c: '96,140,255' },
    ocean:  { label: '深海蓝', a: '96,168,255',  b: '128,232,255', c: '70,92,220' },
    sunset: { label: '暖霞橙', a: '255,152,120', b: '255,206,142', c: '224,96,150' },
    forest: { label: '墨玉绿', a: '112,232,190', b: '176,255,214', c: '62,160,152' }
  };

  var state = { preset: 'aurora', custom: '', particles: true, dim: 0.66 };

  try {
    var saved = JSON.parse(localStorage.getItem(KEY) || '{}');
    if (saved && typeof saved === 'object') {
      ['preset', 'custom', 'particles', 'dim'].forEach(function (k) {
        if (saved[k] !== undefined) state[k] = saved[k];
      });
    }
  } catch (e) { /* 忽略损坏的本地配置 */ }

  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {}
  }

  var root = document.documentElement;

  function applyTheme() {
    var p = PRESETS[state.preset] || PRESETS.aurora;
    root.style.setProperty('--aurora-1', p.a);
    root.style.setProperty('--aurora-2', p.b);
    root.style.setProperty('--aurora-3', p.c);
    root.style.setProperty('--bg-dim', String(state.dim));
    if (state.custom) {
      root.style.setProperty('--bg-image', 'url("' + state.custom + '")');
    } else {
      root.style.removeProperty('--bg-image');
    }
    var swatches = document.querySelectorAll('.zy-swatch[data-preset]');
    for (var i = 0; i < swatches.length; i++) {
      swatches[i].classList.toggle('on', swatches[i].dataset.preset === state.preset);
    }
    var canvas = document.getElementById('zy-particles');
    if (canvas) canvas.style.display = state.particles ? '' : 'none';
    var orbLayer = document.querySelectorAll('#zy-fx .orb');
    for (var j = 0; j < orbLayer.length; j++) {
      orbLayer[j].style.display = state.particles ? '' : 'none';
    }
  }

  /* ---------------- 光斑 + 粒子层 ---------------- */
  function buildFx() {
    if (document.getElementById('zy-fx')) return;
    var fx = document.createElement('div');
    fx.id = 'zy-fx';
    fx.innerHTML = '<div class="orb a"></div><div class="orb b"></div><div class="orb c"></div><canvas id="zy-particles"></canvas>';
    document.body.appendChild(fx);
    startParticles(document.getElementById('zy-particles'));
  }

  function startParticles(canvas) {
    if (!canvas || !canvas.getContext) return;
    var ctx = canvas.getContext('2d');
    var dots = [];
    var w = 0, h = 0, dpr = Math.min(window.devicePixelRatio || 1, 2);
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    function resize() {
      w = canvas.clientWidth || window.innerWidth;
      h = canvas.clientHeight || window.innerHeight;
      canvas.width = Math.max(1, Math.floor(w * dpr));
      canvas.height = Math.max(1, Math.floor(h * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var target = Math.max(18, Math.min(48, Math.round((w * h) / 42000)));
      while (dots.length < target) {
        dots.push({
          x: Math.random() * w, y: Math.random() * h,
          vx: (Math.random() - 0.5) * 0.22, vy: (Math.random() - 0.5) * 0.22,
          r: 0.7 + Math.random() * 1.7, p: Math.random() * Math.PI * 2
        });
      }
      dots.length = target;
    }

    function tick(t) {
      requestAnimationFrame(tick);
      if (!state.particles || !w || !h) return;
      ctx.clearRect(0, 0, w, h);
      for (var i = 0; i < dots.length; i++) {
        var d = dots[i];
        d.x += d.vx; d.y += d.vy;
        if (d.x < -20) d.x = w + 20; if (d.x > w + 20) d.x = -20;
        if (d.y < -20) d.y = h + 20; if (d.y > h + 20) d.y = -20;
        var tw = 0.45 + 0.55 * Math.abs(Math.sin((t || 0) / 1600 + d.p));
        ctx.beginPath();
        ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(213,206,255,' + (0.30 * tw).toFixed(3) + ')';
        ctx.fill();
      }
    }

    resize();
    window.addEventListener('resize', resize);
    if (reduce) { ctx.clearRect(0, 0, w, h); return; }
    requestAnimationFrame(tick);
  }

  /* ---------------- 鼠标视差 ---------------- */
  function bindParallax() {
    var pending = false, tx = 0, ty = 0;
    window.addEventListener('pointermove', function (e) {
      tx = (e.clientX / window.innerWidth - 0.5) * 26;
      ty = (e.clientY / window.innerHeight - 0.5) * 20;
      if (pending) return;
      pending = true;
      requestAnimationFrame(function () {
        root.style.setProperty('--mx', tx.toFixed(1) + 'px');
        root.style.setProperty('--my', ty.toFixed(1) + 'px');
        pending = false;
      });
    }, { passive: true });
  }

  /* ---------------- 按钮波纹 ---------------- */
  function bindRipple() {
    document.addEventListener('pointerdown', function (e) {
      var el = e.target && e.target.closest && e.target.closest('.btn, .tab, button');
      if (!el || el.disabled) return;
      var rect = el.getBoundingClientRect();
      var size = Math.max(rect.width, rect.height);
      var span = document.createElement('span');
      span.className = 'zk-ripple';
      span.style.width = span.style.height = size + 'px';
      span.style.left = (e.clientX - rect.left - size / 2) + 'px';
      span.style.top = (e.clientY - rect.top - size / 2) + 'px';
      el.appendChild(span);
      setTimeout(function () { span.remove(); }, 640);
    }, { passive: true });
  }

  /* ---------------- 卡片光斑跟随 ---------------- */
  function bindCardGlow() {
    document.addEventListener('pointermove', function (e) {
      var card = e.target && e.target.closest && e.target.closest('.card');
      if (!card) return;
      var rect = card.getBoundingClientRect();
      card.style.setProperty('--gx', (e.clientX - rect.left) + 'px');
      card.style.setProperty('--gy', (e.clientY - rect.top) + 'px');
    }, { passive: true });
  }

  /* ---------------- 外观面板 ---------------- */
  function buildPanel() {
    if (document.getElementById('zy-theme-toggle')) return;

    var toggle = document.createElement('button');
    toggle.id = 'zy-theme-toggle';
    toggle.type = 'button';
    toggle.title = '外观 / 动态背景';
    toggle.setAttribute('aria-label', '打开外观设置');
    toggle.textContent = '🎨';

    var panel = document.createElement('div');
    panel.id = 'zy-theme-panel';
    panel.innerHTML = [
      '<h3>外观设置</h3>',
      '<div class="zy-presets">',
      Object.keys(PRESETS).map(function (k) {
        var p = PRESETS[k];
        return '<div class="zy-swatch" data-preset="' + k + '" title="' + p.label + '"' +
          ' style="background:linear-gradient(135deg, rgba(' + p.a + ',1), rgba(' + p.b + ',.85) 55%, rgba(' + p.c + ',1))"></div>';
      }).join(''),
      '</div>',
      '<div class="zy-row"><span>背景图景深</span><input id="zy-dim" type="range" min="0.25" max="0.85" step="0.01"></div>',
      '<div class="zy-row"><span>光斑与粒子</span>',
      '<label class="zy-switch"><input id="zy-particles" type="checkbox" checked> 开启</label></div>',
      '<div class="zy-actions">',
      '<button class="btn" id="zy-upload" type="button">上传背景图</button>',
      '<button class="btn" id="zy-reset" type="button">恢复默认</button>',
      '</div>',
      '<input class="zy-file" id="zy-file" type="file" accept="image/*">',
      '<div style="margin-top:8px;color:#9da2ca;font-size:11.5px">背景图自动铺满裁切，任意尺寸都不会变形。</div>'
    ].join('');

    document.body.appendChild(toggle);
    document.body.appendChild(panel);

    toggle.addEventListener('click', function () { panel.classList.toggle('open'); });

    panel.addEventListener('click', function (e) {
      var sw = e.target.closest('.zy-swatch');
      if (sw) {
        state.preset = sw.dataset.preset;
        state.custom = '';
        applyTheme(); save();
      }
    });

    var dim = panel.querySelector('#zy-dim');
    dim.value = state.dim;
    dim.addEventListener('input', function () {
      state.dim = parseFloat(dim.value) || 0.66;
      applyTheme(); save();
    });

    var parts = panel.querySelector('#zy-particles');
    parts.checked = !!state.particles;
    parts.addEventListener('change', function () {
      state.particles = parts.checked;
      applyTheme(); save();
    });

    var file = panel.querySelector('#zy-file');
    panel.querySelector('#zy-upload').addEventListener('click', function () { file.click(); });
    file.addEventListener('change', function () {
      var f = file.files && file.files[0];
      if (!f) return;
      if (f.size > 6 * 1024 * 1024) { alert('图片建议小于 6MB，否则浏览器缓存会很慢'); }
      var reader = new FileReader();
      reader.onload = function () {
        state.custom = String(reader.result || '');
        applyTheme(); save();
      };
      reader.readAsDataURL(f);
    });

    panel.querySelector('#zy-reset').addEventListener('click', function () {
      state = { preset: 'aurora', custom: '', particles: true, dim: 0.66 };
      dim.value = state.dim;
      parts.checked = true;
      applyTheme(); save();
    });
  }

  function boot() {
    buildFx();
    bindParallax();
    bindRipple();
    bindCardGlow();
    buildPanel();
    applyTheme();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
