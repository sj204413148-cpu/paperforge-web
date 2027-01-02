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

  /* ================================================================ 3. Lightweight Active-Card Spotlight + Subtle Tilt */
  let activeCard = null;
  let activeTilt = null;
  let pendingEvt = null;
  let pointerRaf = 0;

  function clearCardFX(el) {
    if (!el) return;
    el.style.setProperty('--b-alpha', '0');
    el.style.setProperty('--spot-alpha', '0');
    el.style.setProperty('--flare', '0');
  }

  function applyPointerFrame() {
    pointerRaf = 0;
    const e = pendingEvt;
    pendingEvt = null;
    if (!e) return;

    const card = e.target?.closest?.(SPOTLIGHT_SEL) || null;
    if (card !== activeCard) {
      clearCardFX(activeCard);
      activeCard = card;
    }
    if (card) {
      const r = card.getBoundingClientRect();
      card.style.setProperty('--mx', `${(e.clientX - r.left).toFixed(1)}px`);
      card.style.setProperty('--my', `${(e.clientY - r.top).toFixed(1)}px`);
      card.style.setProperty('--b-alpha', '0.72');
      card.style.setProperty('--spot-alpha', '1');
      if (!isReduced()) {
        const tiltEl = card.matches(TILT_SEL) ? card : null;
        if (tiltEl !== activeTilt) {
          if (activeTilt) activeTilt.style.transform = '';
          activeTilt = tiltEl;
        }
        if (tiltEl) {
          const px = (e.clientX - r.left) / Math.max(1, r.width) - 0.5;
          const py = (e.clientY - r.top) / Math.max(1, r.height) - 0.5;
          const maxDeg = tiltEl.classList.contains('auth-card') ? 2.0 : 3.0;
          tiltEl.style.transform = `perspective(900px) rotateX(${(-py * maxDeg * 2).toFixed(2)}deg) rotateY(${(px * maxDeg * 2).toFixed(2)}deg) translateZ(2px)`;
        }
      }
    } else if (activeTilt) {
      activeTilt.style.transform = '';
      activeTilt = null;
    }
  }

  function initPointerFX() {
    if (!isFinePointer()) return;
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse') return;
      pendingEvt = e;
      if (!pointerRaf) pointerRaf = requestAnimationFrame(applyPointerFrame);
    }, { passive: true });

    document.addEventListener('pointerdown', (e) => {
      if (e.pointerType !== 'mouse' || isReduced()) return;
      const card = e.target?.closest?.(SPOTLIGHT_SEL);
      if (card) {
        card.style.setProperty('--flare', '0.85');
        setTimeout(() => card.style.setProperty('--flare', '0'), 220);
      }
    }, { passive: true });

    document.addEventListener('pointerleave', () => {
      clearCardFX(activeCard);
      activeCard = null;
      if (activeTilt) { activeTilt.style.transform = ''; activeTilt = null; }
    }, { passive: true });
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
    let remaining = items.length;
    let onScrollSweep = null;
    const revealItem = (el) => {
      if (el.classList.contains('is-revealed')) return;
      el.classList.add('is-revealed');
      el.querySelectorAll('[data-count]').forEach(animateCounter);
      remaining -= 1;
      if (remaining <= 0 && onScrollSweep) {
        window.removeEventListener('scroll', onScrollSweep);
        window.removeEventListener('pf:ui-updated', onScrollSweep);
      }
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
    onScrollSweep = () => requestAnimationFrame(sweep);
    sweep();
    window.addEventListener('scroll', onScrollSweep, { passive: true });
    window.addEventListener('pf:ui-updated', onScrollSweep);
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
    let timer = 0;

    const isVisible = () => {
      if (document.hidden) return false;
      const av = document.getElementById('authView');
      return !!(av && !av.classList.contains('hidden'));
    };

    function loop() {
      if (!isVisible()) {
        timer = setTimeout(loop, 1500);
        return;
      }
      const full = samples[si];
      if (deleting) {
        ci -= 1;
        el.textContent = full.slice(0, Math.max(0, ci));
        if (ci <= 0) {
          deleting = false;
          si = (si + 1) % samples.length;
          timer = setTimeout(loop, 360);
          return;
        }
        timer = setTimeout(loop, 32);
      } else {
        ci += 1;
        el.textContent = full.slice(0, ci);
        if (ci >= full.length) {
          deleting = true;
          timer = setTimeout(loop, 2400);
          return;
        }
        timer = setTimeout(loop, 58);
      }
    }
    window.addEventListener('pf:ui-updated', () => {
      if (isVisible()) { clearTimeout(timer); timer = setTimeout(loop, 600); }
    });
    timer = setTimeout(loop, 2200);
  }

  function initScannerStage() {
    const stage = document.getElementById('scannerStage');
    const range = document.getElementById('scannerRange');
    if (!stage || !range) return;
    let userActive = false;
    let inViewport = false;
    let dir = 1;
    let pos = 50;
    let rafId = 0;
    let last = 0;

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

    const canRun = () => {
      if (isReduced() || userActive || !inViewport || document.hidden) return false;
      const authView = document.getElementById('authView');
      return !!(authView && !authView.classList.contains('hidden'));
    };

    const stopLoop = () => {
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    };

    const auto = (now) => {
      rafId = 0;
      if (!canRun()) return;
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      pos += dir * dt * 11;
      if (pos >= 76) dir = -1;
      if (pos <= 24) dir = 1;
      setPos(pos);
      rafId = requestAnimationFrame(auto);
    };

    const syncLoop = () => {
      if (canRun()) {
        if (!rafId) {
          last = performance.now();
          rafId = requestAnimationFrame(auto);
        }
      } else {
        stopLoop();
      }
    };

    range.addEventListener('input', () => {
      userActive = true; stopLoop();
      setPos(Number(range.value) || 50);
    });
    stage.addEventListener('pointerenter', () => { userActive = true; stopLoop(); });
    stage.addEventListener('pointerleave', () => { userActive = false; syncLoop(); });
    stage.addEventListener('focusin', () => { userActive = true; stopLoop(); });
    stage.addEventListener('focusout', () => { userActive = false; syncLoop(); });
    document.querySelectorAll('[data-scan-preset]').forEach((b) => {
      b.addEventListener('click', () => {
        userActive = true; stopLoop();
        setPos(Number(b.dataset.scanPreset) || 50);
      });
    });

    if ('IntersectionObserver' in window) {
      const io = new IntersectionObserver((entries) => {
        inViewport = !!entries[0]?.isIntersecting;
        syncLoop();
      }, { threshold: 0.05 });
      io.observe(stage);
    } else {
      inViewport = true;
    }
    document.addEventListener('visibilitychange', syncLoop);
    window.addEventListener('pf:ui-updated', syncLoop);
    syncLoop();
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
