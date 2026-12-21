/* 知言 · Mizuki 白色小猫看板娘
   位于原右下角「接话 / AI 模型」折叠 dock 上方，不遮挡其按钮；可收起为小圆钮。
   同时提供日光 / 晚光模式切换（写入 html[data-mizuki-mode]，localStorage 记住）。 */
(function () {
  'use strict';
  var MODE_KEY = 'zhiyan_mizuki_mode';
  var COLLAPSE_KEY = 'zhiyan_mizuki_pet_collapsed';
  var LOVE_KEY = 'zhiyan_mizuki_pet_love';

  function savedMode() {
    try { return localStorage.getItem(MODE_KEY) === 'night' ? 'night' : 'day'; } catch (e) { return 'day'; }
  }
  function applyMode(mode) {
    document.documentElement.setAttribute('data-mizuki-mode', mode);
    try { localStorage.setItem(MODE_KEY, mode); } catch (e) {}
    var btn = document.getElementById('mz-mode-btn');
    if (btn) btn.textContent = mode === 'night' ? '☀ 日光' : '☾ 晚光';
  }
  // 尽早应用模式，避免闪烁（脚本在 body 末尾，CSS 已加载）
  applyMode(savedMode());

  function css() {
    if (document.getElementById('mz-pet-css')) return;
    var st = document.createElement('style');
    st.id = 'mz-pet-css';
    st.textContent = [
      '#mz-pet{position:fixed;right:16px;bottom:74px;z-index:9997;width:132px;',
      'font:500 13px/1.45 "PingFang SC","Microsoft YaHei",sans-serif;color:#22365e;',
      'user-select:none;-webkit-user-select:none}',
      '#mz-pet .mz-bubble{position:absolute;right:96px;bottom:66px;width:172px;max-width:calc(100vw - 32px);box-sizing:border-box;',
      'padding:11px 13px;border-radius:18px 18px 6px 18px;background:rgba(255,255,255,.92);',
      'border:1px solid rgba(255,255,255,.8);box-shadow:0 14px 36px rgba(35,72,140,.22);',
      '-webkit-backdrop-filter:blur(18px) saturate(1.3);backdrop-filter:blur(18px) saturate(1.3);',
      'opacity:0;transform:translateY(8px) scale(.96);transform-origin:bottom right;pointer-events:none;transition:.28s cubic-bezier(.22,1,.36,1)}',
      '#mz-pet.show-bubble .mz-bubble{opacity:1;transform:none;pointer-events:auto}',
      'html[data-mizuki-mode="night"] #mz-pet{color:#e6efff}',
      'html[data-mizuki-mode="night"] #mz-pet .mz-bubble{background:rgba(24,40,82,.92);border-color:rgba(150,180,245,.4)}',
      '#mz-pet .mz-line{min-height:38px}',
      '#mz-pet .mz-actions{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}',
      '#mz-pet .mz-actions button{cursor:pointer;border:1px solid rgba(126,168,224,.55);background:rgba(232,244,255,.9);',
      'color:#245cae;border-radius:999px;padding:5px 10px;font:600 12px/1.2 inherit;transition:.18s}',
      'html[data-mizuki-mode="night"] #mz-pet .mz-actions button{background:rgba(44,74,140,.75);color:#cfe2ff;border-color:rgba(150,180,245,.45)}',
      '#mz-pet .mz-actions button:hover{transform:translateY(-1px);background:#dcecfd}',
      'html[data-mizuki-mode="night"] #mz-pet .mz-actions button:hover{background:rgba(64,102,180,.85)}',
      '#mz-pet .mz-love{margin-top:7px;font-size:11px;opacity:.72}',
      '#mz-pet .mz-cat{width:132px;height:132px;cursor:pointer;filter:drop-shadow(0 14px 20px rgba(35,72,140,.28));',
      'animation:mz-bob 3.2s ease-in-out infinite;transform-origin:50% 92%}',
      '#mz-pet.happy .mz-cat{animation:mz-hop .6s cubic-bezier(.22,1,.36,1)}',
      '@keyframes mz-bob{50%{transform:translateY(-6px) rotate(-1deg)}}',
      '@keyframes mz-hop{35%{transform:translateY(-26px) scale(1.04,.96)}70%{transform:translateY(2px) scale(.97,1.03)}}',
      '#mz-pet .mz-eye{transform-origin:center;transform-box:fill-box;animation:mz-blink 4.4s infinite}',
      '@keyframes mz-blink{0%,92%,100%{transform:scaleY(1)}95%{transform:scaleY(.08)}}',
      '#mz-pet .mz-tail{transform-origin:88% 88%;transform-box:fill-box;animation:mz-wag 1.7s ease-in-out infinite}',
      '@keyframes mz-wag{50%{transform:rotate(14deg)}}',
      '#mz-pet .mz-ear-l{transform-origin:80% 90%;transform-box:fill-box;animation:mz-ear 5s ease-in-out infinite}',
      '#mz-pet .mz-ear-r{transform-origin:20% 90%;transform-box:fill-box;animation:mz-ear 5s ease-in-out infinite;animation-delay:2.4s}',
      '@keyframes mz-ear{0%,86%,100%{transform:rotate(0)}90%{transform:rotate(-9deg)}94%{transform:rotate(5deg)}}',
      '#mz-pet .mz-heart{position:absolute;right:44px;bottom:104px;color:#5b8fe0;font-size:19px;pointer-events:none;',
      'animation:mz-rise 1.15s ease-out forwards;text-shadow:0 2px 8px rgba(91,143,224,.5)}',
      '@keyframes mz-rise{to{transform:translateY(-74px) rotate(16deg) scale(1.35);opacity:0}}',
      '#mz-pet .mz-collapse{position:absolute;top:2px;right:2px;width:24px;height:24px;border-radius:50%;cursor:pointer;',
      'border:1px solid rgba(126,168,224,.55);background:rgba(255,255,255,.9);color:#5d7ca8;font-size:13px;line-height:1;',
      'display:grid;place-items:center;opacity:0;transition:.2s;z-index:2}',
      '#mz-pet:hover .mz-collapse,#mz-pet.show-bubble .mz-collapse{opacity:1}',
      '#mz-pet-mini{position:fixed;right:16px;bottom:74px;z-index:9997;width:52px;height:52px;border-radius:50%;cursor:pointer;',
      'border:1px solid rgba(255,255,255,.85);background:rgba(255,255,255,.92);box-shadow:0 12px 28px rgba(35,72,140,.26);',
      'display:none;place-items:center;padding:5px;-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px);transition:.2s}',
      '#mz-pet-mini:hover{transform:translateY(-2px) scale(1.05)}',
      'html[data-mizuki-mode="night"] #mz-pet-mini{background:rgba(24,40,82,.92);border-color:rgba(150,180,245,.45)}',
      '#mz-pet.collapsed{display:none}',
      '#mz-pet-mini.on{display:grid}',
      '@media(max-width:760px){',
      '#mz-pet{right:4px;bottom:calc(104px + env(safe-area-inset-bottom));width:64px}',
      '#mz-pet .mz-cat{width:64px;height:64px}',
      '#mz-pet .mz-bubble{right:52px;bottom:40px;width:152px}',
      '#mz-pet-mini{right:12px;bottom:calc(140px + env(safe-area-inset-bottom));width:48px;height:48px}',
      '}',
      '@media(prefers-reduced-motion:reduce){#mz-pet .mz-cat,#mz-pet .mz-tail,#mz-pet .mz-ear-l,#mz-pet .mz-ear-r{animation:none}}'
    ].join('');
    document.head.appendChild(st);
  }

  var CAT_SVG =
    '<svg class="mz-cat" viewBox="0 0 220 220" role="img" aria-label="白色小猫看板娘">' +
    '<path class="mz-tail" d="M168 168 Q214 150 204 102 Q198 80 179 87 Q195 118 157 143 Z" fill="#f4f8ff" stroke="#a9c4e8" stroke-width="4"/>' +
    '<path class="mz-ear-l" d="M54 64 L40 16 Q72 22 84 50 Z" fill="#ffffff" stroke="#a9c4e8" stroke-width="4" stroke-linejoin="round"/>' +
    '<path class="mz-ear-r" d="M166 64 L180 16 Q148 22 136 50 Z" fill="#ffffff" stroke="#a9c4e8" stroke-width="4" stroke-linejoin="round"/>' +
    '<path d="M56 53 L49 30 Q64 35 71 48 Z" fill="#cfe2fb"/><path d="M164 53 L171 30 Q156 35 149 48 Z" fill="#cfe2fb"/>' +
    '<ellipse cx="110" cy="106" rx="67" ry="59" fill="#ffffff" stroke="#a9c4e8" stroke-width="4"/>' +
    '<path d="M46 92 Q52 44 110 42 Q168 44 174 92 Q156 62 138 80 Q126 56 110 76 Q94 54 80 80 Q62 62 46 92Z" fill="#e8f1fd"/>' +
    '<g class="mz-pupils">' +
      '<g class="mz-eye"><ellipse cx="84" cy="110" rx="10" ry="14" fill="#2b4f96"/><circle cx="88" cy="104" r="4" fill="#fff"/><circle cx="80" cy="116" r="2.4" fill="#9cc3f5"/></g>' +
      '<g class="mz-eye"><ellipse cx="136" cy="110" rx="10" ry="14" fill="#2b4f96"/><circle cx="140" cy="104" r="4" fill="#fff"/><circle cx="132" cy="116" r="2.4" fill="#9cc3f5"/></g>' +
    '</g>' +
    '<ellipse cx="63" cy="129" rx="12" ry="6.5" fill="#bcd6f7" opacity=".9"/><ellipse cx="157" cy="129" rx="12" ry="6.5" fill="#bcd6f7" opacity=".9"/>' +
    '<path d="M101 128 Q106 134 110 128 Q114 134 119 128" fill="none" stroke="#5b7fb8" stroke-width="3.4" stroke-linecap="round"/>' +
    '<path d="M76 160 Q110 148 144 160 L156 200 Q110 212 64 200 Z" fill="#7aa9e6" stroke="#4a7fc4" stroke-width="4" stroke-linejoin="round"/>' +
    '<path d="M92 156 L110 172 L128 156 L119 149 L110 158 L101 149 Z" fill="#ffffff"/>' +
    '<circle cx="110" cy="180" r="8" fill="#ffd66e" stroke="#dfa93a" stroke-width="2.4"/>' +
    '<path d="M70 166 Q47 178 43 196" fill="none" stroke="#e8f1fd" stroke-width="14" stroke-linecap="round"/>' +
    '<path d="M150 166 Q173 178 177 196" fill="none" stroke="#e8f1fd" stroke-width="14" stroke-linecap="round"/>' +
    '<ellipse cx="88" cy="208" rx="17" ry="8" fill="#dcecfd"/><ellipse cx="132" cy="208" rx="17" ry="8" fill="#dcecfd"/>' +
    '</svg>';

  var LINES = [
    '窗边的光正好，今天也陪你整理群聊。',
    '听懂每一句群聊，发现值得关注的声音。',
    '累了就喝口热的，我在这里陪坐一会儿。',
    '有新的消息进来啦，要我帮你看看吗？',
    '蓝紫色的傍晚，最适合慢慢做事了。'
  ];

  function build() {
    if (document.getElementById('mz-pet')) return;
    css();
    var love = 0;
    try { love = parseInt(localStorage.getItem(LOVE_KEY) || '0', 10) || 0; } catch (e) {}

    var pet = document.createElement('div');
    pet.id = 'mz-pet';
    pet.innerHTML =
      '<div class="mz-bubble" role="status">' +
        '<div class="mz-line"></div>' +
        '<div class="mz-actions">' +
          '<button type="button" data-act="pat">摸摸头</button>' +
          '<button type="button" data-act="feed">喂小鱼干</button>' +
          '<button type="button" id="mz-mode-btn" data-act="mode">☾ 晚光</button>' +
        '</div>' +
        '<div class="mz-love"></div>' +
      '</div>' +
      '<button type="button" class="mz-collapse" aria-label="收起小猫" title="收起小猫">×</button>' +
      CAT_SVG;
    document.body.appendChild(pet);

    var mini = document.createElement('button');
    mini.id = 'mz-pet-mini';
    mini.type = 'button';
    mini.setAttribute('aria-label', '展开小猫看板娘');
    mini.title = '展开小猫';
    mini.innerHTML = CAT_SVG.replace('class="mz-cat"', 'width="42" height="42"');
    document.body.appendChild(mini);

    var line = pet.querySelector('.mz-line');
    var loveEl = pet.querySelector('.mz-love');
    var idx = 0;
    function say(text) { line.textContent = text; }
    function paintLove() { loveEl.textContent = '好感度 ' + love; }
    say(LINES[0]); paintLove(); applyMode(savedMode());

    var hideTimer = null;
    function showBubble(autoHide) {
      pet.classList.add('show-bubble');
      clearTimeout(hideTimer);
      if (autoHide) hideTimer = setTimeout(function () { pet.classList.remove('show-bubble'); }, 5200);
    }
    function hearts(n) {
      for (var i = 0; i < n; i++) {
        var h = document.createElement('span');
        h.className = 'mz-heart'; h.textContent = '♥';
        h.style.right = (34 + Math.random() * 62) + 'px';
        h.style.animationDelay = (i * 0.09) + 's';
        pet.appendChild(h);
        setTimeout(function (el) { el.remove(); }, 1500, h);
      }
    }
    function act(text, add) {
      love += add;
      try { localStorage.setItem(LOVE_KEY, String(love)); } catch (e) {}
      say(text); paintLove(); hearts(4); showBubble(true);
      pet.classList.remove('happy'); void pet.offsetWidth; pet.classList.add('happy');
    }

    pet.querySelector('.mz-cat').addEventListener('click', function () {
      if (pet.classList.contains('show-bubble')) act('嘿嘿，被摸头啦。', 1);
      else { say(LINES[idx % LINES.length]); showBubble(true); }
    });
    pet.querySelector('[data-act="pat"]').addEventListener('click', function () { act('嘿嘿，被摸头啦，好感度上升。', 1); });
    pet.querySelector('[data-act="feed"]').addEventListener('click', function () { act('小鱼干！又有力气陪你看群聊啦。', 3); });
    pet.querySelector('[data-act="mode"]').addEventListener('click', function () {
      var next = savedMode() === 'night' ? 'day' : 'night';
      applyMode(next);
      act(next === 'night' ? '晚光打开啦，窗外是蓝紫色的夜。' : '日光回来啦，窗边亮堂堂的。', 0);
    });
    pet.querySelector('.mz-collapse').addEventListener('click', function (e) {
      e.stopPropagation();
      pet.classList.add('collapsed'); mini.classList.add('on');
      try { localStorage.setItem(COLLAPSE_KEY, '1'); } catch (err) {}
    });
    mini.addEventListener('click', function () {
      pet.classList.remove('collapsed'); mini.classList.remove('on');
      try { localStorage.setItem(COLLAPSE_KEY, '0'); } catch (err) {}
      say('我回来啦。'); showBubble(true);
    });

    var collapsed = false;
    try { collapsed = localStorage.getItem(COLLAPSE_KEY) === '1'; } catch (e) {}
    if (collapsed) { pet.classList.add('collapsed'); mini.classList.add('on'); }

    // 不再自动弹气泡：默认只留小猫，悬停/点击才展开，避免遮挡右侧图表卡片
    var hoverTimer = null;
    pet.addEventListener('mouseenter', function () {
      clearTimeout(hoverTimer);
      if (!pet.classList.contains('show-bubble')) showBubble(false);
    });
    pet.addEventListener('mouseleave', function () {
      clearTimeout(hoverTimer);
      hoverTimer = setTimeout(function () {
        if (!pet.classList.contains('happy')) pet.classList.remove('show-bubble');
      }, 600);
    });

    // 眼睛跟随鼠标
    var pupils = pet.querySelector('.mz-pupils');
    var raf = null;
    document.addEventListener('pointermove', function (e) {
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = null;
        var r = pet.getBoundingClientRect();
        if (!r.width) return;
        var dx = (e.clientX - (r.left + r.width / 2)) / window.innerWidth;
        var dy = (e.clientY - (r.top + r.height / 2)) / window.innerHeight;
        var x = Math.max(-5, Math.min(5, dx * 14));
        var y = Math.max(-4, Math.min(4, dy * 10));
        pupils.setAttribute('transform', 'translate(' + x.toFixed(1) + ' ' + y.toFixed(1) + ')');
      });
    }, { passive: true });

    setInterval(function () {
      if (pet.classList.contains('collapsed') || pet.classList.contains('show-bubble')) return;
      idx = (idx + 1) % LINES.length;
      say(LINES[idx]);   // 只换台词，不自动弹气泡
      pet.classList.remove('happy'); void pet.offsetWidth; pet.classList.add('happy');
    }, 26000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', build);
  else build();
})();
