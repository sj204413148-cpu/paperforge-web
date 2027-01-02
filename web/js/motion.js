/* 文枢 v2.6.2 — 克制、低干扰的零依赖交互与动效脚本 */
(() => {
  'use strict';

  const reduceQuery = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  let isReduced = () => !!(reduceQuery && reduceQuery.matches);
  const THEME_KEY = 'pf_theme';
  const SPOTLIGHT_SEL = '.card, .welcome-card, .feat, .stage-card, .metric, .stat-tile';
  const PROXIMITY = 72;
  const SMOOTHING = 0.22;

  /* ================================================================ 1. Theme Switcher */
  function applyTheme(theme) {
    const t = theme === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
    const btn = document.getElementById('btnThemeToggle');
    if (btn) {
      btn.textContent = t === 'light' ? '🌙' : '☀';
      btn.title = t === 'light' ? '切换深色主题' : '切换浅色主题';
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

  /* ================================================================ 2. Subtle Pointer Spotlight (Desktop Mouse Only) */
  let pointerX = -9999;
  let pointerY = -9999;
  let smoothX = -9999;
  let smoothY = -9999;
  let rafRunning = false;
  let lastMoveTime = 0;

  function tickPointerFX() {
    if (isReduced()) { rafRunning = false; return; }
    const dx = pointerX - smoothX;
    const dy = pointerY - smoothY;
    smoothX += dx * SMOOTHING;
    smoothY += dy * SMOOTHING;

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
        const proxAlpha = inside ? 0.55 : Math.max(0, 1 - dist / PROXIMITY) * 0.35;
        el.style.setProperty('--b-alpha', proxAlpha.toFixed(3));
        el.style.setProperty('--spot-alpha', inside ? '0.65' : '0');
      } else {
        el.style.setProperty('--b-alpha', '0');
        el.style.setProperty('--spot-alpha', '0');
      }
    });

    const stillMoving = Math.abs(dx) > 0.4 || Math.abs(dy) > 0.4 || (performance.now() - lastMoveTime < 90);
    if (stillMoving) requestAnimationFrame(tickPointerFX);
    else rafRunning = false;
  }

  const finePointerQuery = window.matchMedia ? window.matchMedia('(hover: hover) and (pointer: fine)') : null;
  const isFinePointer = () => !!(finePointerQuery && finePointerQuery.matches);

  function initPointerFX() {
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse' || !isFinePointer() || isReduced()) return;
      if (smoothX < -5000) { smoothX = e.clientX; smoothY = e.clientY; }
      pointerX = e.clientX;
      pointerY = e.clientY;
      lastMoveTime = performance.now();
      if (!rafRunning) {
        rafRunning = true;
        requestAnimationFrame(tickPointerFX);
      }
    }, { passive: true });
  }

  /* ================================================================ 3. Context Meter Progress Bar */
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

  /* ================================================================ 4. Sliding Tab Gliders */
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
    syncGlider(document.getElementById('qcCaseTabs'), '.seg-tab.active');
    syncGlider(document.getElementById('qcViewTabs'), '.seg-tab.active');
  }

  function initGliders() {
    syncAllGliders();
    document.addEventListener('click', (e) => {
      if (e.target.closest?.('.tab, .auth-tab, .seg-tab')) requestAnimationFrame(syncAllGliders);
    });
    window.addEventListener('resize', () => requestAnimationFrame(syncAllGliders), { passive: true });
    window.addEventListener('orientationchange', () => setTimeout(() => requestAnimationFrame(syncAllGliders), 120), { passive: true });
    window.addEventListener('pf:ui-updated', () => requestAnimationFrame(syncAllGliders));
    const mo = new MutationObserver(() => requestAnimationFrame(syncAllGliders));
    ['workspaceView', 'authView', 'appLayout', 'authSheetModal'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) mo.observe(el, { attributes: true, attributeFilter: ['class'] });
    });
  }

  /* ================================================================ 5. Console Running State */
  function initConsoleBeam() {
    const dot = document.getElementById('consoleDot');
    const wrap = document.getElementById('consoleWrap');
    if (!dot || !wrap) return;
    const sync = () => wrap.classList.toggle('is-running', dot.classList.contains('running'));
    sync();
    new MutationObserver(sync).observe(dot, { attributes: true, attributeFilter: ['class'] });
  }

  /* ================================================================ 6. Landing Scroll Reveal (Gentle Fade) */
  function initScrollReveal() {
    const items = document.querySelectorAll('[data-reveal]');
    if (!items.length) return;
    if (isReduced() || !('IntersectionObserver' in window)) {
      items.forEach((el) => el.classList.add('is-revealed'));
      return;
    }
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-revealed');
          io.unobserve(entry.target);
        }
      });
    }, { threshold: 0.1 });
    items.forEach((el) => io.observe(el));
  }

  /* ================================================================ 7. Auth Sheet Shortcuts */
  function initAuthFocusLinks() {
    document.addEventListener('click', (e) => {
      const trigger = e.target?.closest?.('[data-focus-auth]');
      if (!trigger) return;
      const mode = trigger.dataset.focusAuth === 'register' ? 'register' : 'login';
      window.dispatchEvent(new CustomEvent('pf:open-auth', { detail: { mode } }));
    });
  }

  /* ================================================================ Boot */
  function boot() {
    initTheme();
    initPointerFX();
    initContextMeter();
    initGliders();
    initConsoleBeam();
    initScrollReveal();
    initAuthFocusLinks();
    setTimeout(syncAllGliders, 60);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
