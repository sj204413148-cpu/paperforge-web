/* 文枢 — 零依赖交互与动效引擎 */
(() => {
  'use strict';

  const reduceQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  const isReduced = () => !!(reduceQuery && reduceQuery.matches);
  const finePointerQuery = window.matchMedia ? window.matchMedia('(hover: hover) and (pointer: fine)') : null;
  const isFinePointer = () => !!(finePointerQuery && finePointerQuery.matches);
  const THEME_KEY = 'pf_theme';
  const SPOTLIGHT_SEL = '.card, .welcome-card, .auth-card, .feat, .stage-card, .metric, .stat-tile';
  const TILT_SEL = '.feat, .auth-card';
  const PROXIMITY = 80;
  const SMOOTHING = 0.24;

  /* ================================================================ 1. Theme Switcher */
  function applyTheme(theme) {
    const t = theme === 'light' ? 'light' : 'dark';
    const root = document.documentElement;
    root.classList.add('theme-switching');
    root.dataset.theme = t;
    void root.offsetHeight;
    requestAnimationFrame(() => root.classList.remove('theme-switching'));
    const btn = document.getElementById('btnThemeToggle');
    if (btn) {
      const ico = btn.querySelector('.tb-ico');
      const lbl = btn.querySelector('.tb-lbl');
      const iconText = t === 'light' ? '🌙' : '☀';
      if (ico) ico.textContent = iconText;
      else btn.textContent = iconText;
      if (lbl) lbl.textContent = t === 'light' ? '暗黑主题' : '暖白主题';
      btn.title = t === 'light' ? '切换曜石暗黑主题' : '切换书斋暖白主题';
      btn.setAttribute('aria-label', btn.title);
    }
    try { localStorage.setItem(THEME_KEY, t); } catch {}
  }

  function initTheme() {
    let saved = 'dark';
    try { saved = localStorage.getItem(THEME_KEY) || 'dark'; } catch {}
    applyTheme(saved);
    const btn = document.getElementById('btnThemeToggle');
    if (btn) {
      btn.addEventListener('click', () => {
        const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
        applyTheme(next);
        requestAnimationFrame(() => syncAllGliders());
      });
    }
  }

  /* ================================================================ 2. Mobile Topbar "更多" Menu */
  function initTopbarMenu() {
    const btn = document.getElementById('btnTopbarMore');
    const menu = document.getElementById('topbarActions');
    if (!btn || !menu) return;
    const setOpen = (open) => {
      menu.classList.toggle('is-mobile-open', !!open);
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    };
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      setOpen(!menu.classList.contains('is-mobile-open'));
    });
    menu.addEventListener('click', (e) => {
      if (e.target.closest('button')) setOpen(false);
    });
    document.addEventListener('click', (e) => {
      if (!menu.contains(e.target) && e.target !== btn) setOpen(false);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') setOpen(false);
    });
    window.addEventListener('resize', () => {
      if (window.innerWidth > 640) setOpen(false);
    }, { passive: true });
  }

  /* ================================================================ 3. Lerp Spotlight + Proximity Glow + Aurora Parallax + Tilt */
  let pointerX = -9999;
  let pointerY = -9999;
  let smoothX = -9999;
  let smoothY = -9999;
  let flare = 0;
  let rafRunning = false;
  let lastMoveTime = 0;

  function tickPointerFX() {
    const dx = pointerX - smoothX;
    const dy = pointerY - smoothY;
    smoothX += dx * SMOOTHING;
    smoothY += dy * SMOOTHING;
    flare *= 0.86;

    if (!isReduced() && pointerX >= 0) {
      const ratio = (smoothX / Math.max(1, window.innerWidth) - 0.5) * 68;
      document.documentElement.style.setProperty('--aurora-x', `${ratio.toFixed(1)}px`);
    }

    const cards = document.querySelectorAll(SPOTLIGHT_SEL);
    cards.forEach((el) => {
      if (el.offsetParent === null) return;
      const r = el.getBoundingClientRect();
      if (r.bottom < -PROXIMITY || r.top > window.innerHeight + PROXIMITY) return;

      const cx = Math.max(r.left, Math.min(smoothX, r.right));
      const cy = Math.max(r.top, Math.min(smoothY, r.bottom));
      const dist = Math.hypot(smoothX - cx, smoothY - cy);
      const inside = dist === 0;

      if (inside || dist <= PROXIMITY) {
        el.style.setProperty('--mx', `${(smoothX - r.left).toFixed(1)}px`);
        el.style.setProperty('--my', `${(smoothY - r.top).toFixed(1)}px`);
        const proxAlpha = inside ? 0.72 : Math.max(0, 1 - dist / PROXIMITY) * 0.52;
        el.style.setProperty('--b-alpha', proxAlpha.toFixed(3));
        el.style.setProperty('--spot-alpha', inside ? '1' : '0');
        el.style.setProperty('--flare', inside ? flare.toFixed(3) : '0');
      } else {
        el.style.setProperty('--b-alpha', '0');
        el.style.setProperty('--spot-alpha', '0');
        el.style.setProperty('--flare', '0');
      }
    });

    const stillMoving = Math.abs(dx) > 0.35 || Math.abs(dy) > 0.35 || flare > 0.02 || (performance.now() - lastMoveTime < 120);
    if (stillMoving) requestAnimationFrame(tickPointerFX);
    else rafRunning = false;
  }

  function kickFX() {
    if (!rafRunning) {
      rafRunning = true;
      requestAnimationFrame(tickPointerFX);
    }
  }

  function initPointerFX() {
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse' || !isFinePointer()) return;
      if (smoothX < -5000) { smoothX = e.clientX; smoothY = e.clientY; }
      pointerX = e.clientX;
      pointerY = e.clientY;
      lastMoveTime = performance.now();
      kickFX();

      if (!isReduced()) {
        const tiltEl = e.target?.closest?.(TILT_SEL);
        if (tiltEl) {
          const r = tiltEl.getBoundingClientRect();
          const px = (e.clientX - r.left) / Math.max(1, r.width) - 0.5;
          const py = (e.clientY - r.top) / Math.max(1, r.height) - 0.5;
          const maxDeg = tiltEl.classList.contains('auth-card') ? 2.4 : 3.6;
          tiltEl.style.transform = `perspective(900px) rotateX(${(-py * maxDeg * 2).toFixed(2)}deg) rotateY(${(px * maxDeg * 2).toFixed(2)}deg) translateZ(2px)`;
        }
      }
    }, { passive: true });

    document.addEventListener('pointerdown', (e) => {
      if (e.pointerType !== 'mouse' || !isFinePointer() || isReduced()) return;
      flare = 1.0;
      lastMoveTime = performance.now();
      kickFX();
    }, { passive: true });

    if (!isReduced()) {
      document.addEventListener('pointerout', (e) => {
        const tiltEl = e.target?.closest?.(TILT_SEL);
        if (!tiltEl) return;
        const to = e.relatedTarget;
        if (!to || !tiltEl.contains(to)) tiltEl.style.transform = '';
      }, { passive: true });
    }
  }

  /* ================================================================ 4. BlurText Hero Titles */
  function initBlurText() {
    if (isReduced()) return;
    document.querySelectorAll('#welcomeView h1').forEach((el) => {
      if (el.dataset.blurApplied) return;
      const text = (el.textContent || '').trim();
      if (!text) return;
      el.dataset.blurApplied = '1';
      el.setAttribute('aria-label', text);
      el.textContent = '';
      [...text].forEach((ch, idx) => {
        const span = document.createElement('span');
        span.className = 'blur-seg';
        span.textContent = ch === ' ' ? '\u00A0' : ch;
        span.style.animationDelay = `${Math.min(idx * 42, 420)}ms`;
        span.setAttribute('aria-hidden', 'true');
        el.appendChild(span);
      });
    });
  }

  /* ================================================================ 5. ClickSpark on Primary CTAs */
  function spawnSparks(x, y) {
    const count = 8;
    for (let i = 0; i < count; i++) {
      const sp = document.createElement('span');
      sp.className = 'click-spark';
      sp.style.left = `${x}px`;
      sp.style.top = `${y}px`;
      sp.style.setProperty('--ang', `${i * (360 / count) + 12}deg`);
      document.body.appendChild(sp);
      setTimeout(() => sp.remove(), 340);
    }
  }

  function initClickSpark() {
    if (isReduced()) return;
    document.addEventListener('click', (e) => {
      const btn = e.target?.closest?.('.btn-primary');
      if (!btn || btn.disabled) return;
      if (e.clientX === 0 && e.clientY === 0) return;
      spawnSparks(e.clientX, e.clientY);
    }, { passive: true });
  }

  /* ================================================================ 6. Context Meter Progress Bar */
  function syncContextMeter() {
    const card = document.getElementById('projectSummary');
    if (!card || card.classList.contains('hidden')) return;
    if (card.querySelector('.ctx-meter')) return;
    const rows = card.querySelectorAll('.summary-row');
    if (!rows.length) return;
    const m = (rows[0].textContent || '').match(/(\d+)\s*\/\s*(\d+)/);
    if (!m) return;
    const cur = Number(m[1]) || 0;
    const target = Math.max(1, Number(m[2]) || 1);
    const pct = Math.min(100, Math.round((cur / target) * 100));
    const meter = document.createElement('div');
    meter.className = 'ctx-meter';
    meter.title = `字数完成度 ${pct}%`;
    const fill = document.createElement('div');
    fill.className = 'ctx-meter-fill';
    fill.style.width = `${pct}%`;
    meter.appendChild(fill);
    rows[0].insertAdjacentElement('afterend', meter);
  }

  function initContextMeter() {
    const card = document.getElementById('projectSummary');
    if (!card) return;
    syncContextMeter();
    new MutationObserver(syncContextMeter).observe(card, { childList: true, attributes: true, attributeFilter: ['class'] });
  }

  /* ================================================================ 7. Spring Sliding Tab Gliders */
  function ensureGlider(container) {
    if (!container) return null;
    let glider = container.querySelector(':scope > .tab-glider');
    if (!glider) {
      glider = document.createElement('div');
      glider.className = 'tab-glider';
      glider.setAttribute('aria-hidden', 'true');
      container.prepend(glider);
    }
    return glider;
  }

  function syncGlider(container, activeSel) {
    if (!container) return;
    const glider = ensureGlider(container);
    const active = container.querySelector(activeSel);
    if (!active || active.classList.contains('hidden') || container.offsetParent === null) {
      glider.style.opacity = '0';
      return;
    }
    const width = active.offsetWidth;
    if (width <= 0) { glider.style.opacity = '0'; return; }
    glider.style.opacity = '1';
    glider.style.width = `${width}px`;
    glider.style.transform = `translate3d(${active.offsetLeft}px, 0, 0)`;
  }

  function syncAllGliders() {
    syncGlider(document.getElementById('mainTabs'), '.tab.active');
    syncGlider(document.querySelector('.auth-tabs'), '.auth-tab.active');
  }

  function initGliders() {
    syncAllGliders();
    document.addEventListener('click', (e) => {
      if (e.target.closest?.('.tab, .auth-tab')) requestAnimationFrame(syncAllGliders);
    });
    window.addEventListener('resize', () => requestAnimationFrame(syncAllGliders), { passive: true });
    window.addEventListener('orientationchange', () => setTimeout(() => requestAnimationFrame(syncAllGliders), 120), { passive: true });
    window.addEventListener('pf:ui-updated', () => requestAnimationFrame(syncAllGliders));
    const mo = new MutationObserver(() => requestAnimationFrame(syncAllGliders));
    ['workspaceView', 'authView', 'appLayout'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) mo.observe(el, { attributes: true, attributeFilter: ['class'] });
    });
  }

  /* ================================================================ 8. Console Scan Beam */
  function initConsoleBeam() {
    const dot = document.getElementById('consoleDot');
    const wrap = document.getElementById('consoleWrap');
    if (!dot || !wrap) return;
    const sync = () => wrap.classList.toggle('is-running', dot.classList.contains('running'));
    sync();
    new MutationObserver(sync).observe(dot, { attributes: true, attributeFilter: ['class'] });
  }

  /* ================================================================ 9. Landing Scroll Reveal, Counter, Typing & Scanner */
  function animateCounter(el) {
    if (el.dataset.counted) return;
    el.dataset.counted = '1';
    const target = Number(el.dataset.count) || 0;
    if (target === 0 || isReduced()) {
      el.textContent = String(target);
      return;
    }
    const duration = 900;
    const t0 = performance.now();
    function step(now) {
      const p = Math.min(1, (now - t0) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = String(Math.round(target * eased));
      if (p < 1) requestAnimationFrame(step);
      else el.textContent = String(target);
    }
    requestAnimationFrame(step);
  }

  function initScrollReveal() {
    const items = [...document.querySelectorAll('[data-reveal]')];
    if (!items.length) return;
    const revealItem = (el) => {
      if (el.classList.contains('is-revealed')) return;
      el.classList.add('is-revealed');
      el.querySelectorAll('[data-count]').forEach(animateCounter);
    };
    if (isReduced() || !('IntersectionObserver' in window)) {
      items.forEach(revealItem);
      return;
    }
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          revealItem(entry.target);
          io.unobserve(entry.target);
        }
      });
    }, { threshold: 0.02, rootMargin: '0px 0px 100px 0px' });
    items.forEach((el) => io.observe(el));

    const sweep = () => {
      const vh = window.innerHeight || 900;
      items.forEach((el) => {
        if (el.classList.contains('is-revealed')) return;
        const r = el.getBoundingClientRect();
        if (r.top < vh + 100 && r.height > 0) {
          revealItem(el);
          io.unobserve(el);
        }
      });
    };
    sweep();
    window.addEventListener('scroll', () => requestAnimationFrame(sweep), { passive: true });
    window.addEventListener('pf:ui-updated', () => requestAnimationFrame(sweep));
  }

  function initHeroTyping() {
    const el = document.getElementById('heroTypingText');
    if (!el || isReduced()) return;
    const samples = [
      '大语言模型驱动的文献综述质量评估与引用忠实度研究',
      '数字化转型对制造业企业绿色创新绩效的影响机制分析',
      '基于多模态注意力融合的低空无人机目标检测算法设计',
    ];
    let si = 0;
    let ci = samples[0].length;
    let deleting = true;

    function loop() {
      const full = samples[si];
      if (deleting) {
        ci -= 1;
        el.textContent = full.slice(0, Math.max(0, ci));
        if (ci <= 0) {
          deleting = false;
          si = (si + 1) % samples.length;
          setTimeout(loop, 360);
          return;
        }
        setTimeout(loop, 28);
      } else {
        ci += 1;
        el.textContent = full.slice(0, ci);
        if (ci >= full.length) {
          deleting = true;
          setTimeout(loop, 2400);
          return;
        }
        setTimeout(loop, 56);
      }
    }
    setTimeout(loop, 2200);
  }

  function initScannerStage() {
    const stage = document.getElementById('scannerStage');
    const range = document.getElementById('scannerRange');
    if (!stage || !range) return;
    let userActive = false;
    let dir = 1;
    let pos = 50;

    const setPos = (val) => {
      pos = Math.max(8, Math.min(92, val));
      stage.style.setProperty('--scan-pos', `${pos.toFixed(1)}%`);
      range.value = String(Math.round(pos));
      const readout = document.getElementById('scannerReadout');
      if (readout) {
        const before = Math.round(pos);
        readout.textContent = `当前：优化前 ${before}% / 优化后 ${100 - before}%`;
      }
    };

    range.addEventListener('input', () => {
      userActive = true;
      setPos(Number(range.value) || 50);
    });
    stage.addEventListener('pointerenter', () => { userActive = true; });
    stage.addEventListener('pointerleave', () => { userActive = false; });
    stage.addEventListener('focusin', () => { userActive = true; });
    stage.addEventListener('focusout', () => { userActive = false; });
    document.querySelectorAll('[data-scan-preset]').forEach((b) => {
      b.addEventListener('click', () => {
        userActive = true;
        setPos(Number(b.dataset.scanPreset) || 50);
      });
    });

    if (!isReduced()) {
      let last = performance.now();
      const auto = (now) => {
        const dt = Math.min(0.1, (now - last) / 1000);
        last = now;
        const authView = document.getElementById('authView');
        if (!userActive && authView && !authView.classList.contains('hidden')) {
          pos += dir * dt * 11;
          if (pos >= 76) dir = -1;
          if (pos <= 24) dir = 1;
          setPos(pos);
        }
        requestAnimationFrame(auto);
      };
      requestAnimationFrame(auto);
    }
  }

  function initAuthFocusLinks() {
    document.addEventListener('click', (e) => {
      const trigger = e.target?.closest?.('[data-focus-auth]');
      if (!trigger) return;
      const mode = trigger.dataset.focusAuth;
      const tab = mode === 'register'
        ? document.getElementById('authTabRegister')
        : document.getElementById('authTabLogin');
      if (tab && !tab.classList.contains('hidden')) tab.click();
      document.getElementById('authCard')?.scrollIntoView({
        behavior: isReduced() ? 'auto' : 'smooth',
        block: 'center',
      });
      setTimeout(() => {
        const input = mode === 'register'
          ? document.getElementById('regEmail')
          : document.getElementById('loginEmail');
        if (input && input.offsetParent !== null) input.focus({ preventScroll: true });
      }, isReduced() ? 0 : 420);
    });
  }

  /* ================================================================ Boot */
  function boot() {
    initTheme();
    initTopbarMenu();
    initPointerFX();
    initBlurText();
    initClickSpark();
    initContextMeter();
    initGliders();
    initConsoleBeam();
    initScrollReveal();
    initHeroTyping();
    initScannerStage();
    initAuthFocusLinks();
    setTimeout(syncAllGliders, 60);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
