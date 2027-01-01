/* 文枢 v2.5 — 零构建原生通用工具与本地草稿防丢模块 */
(function (global) {
  'use strict';

  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, function (c) {
      return {
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      }[c];
    });
  }

  function countChars(text) {
    return String(text || '').replace(/\s+/g, '').length;
  }

  function safeUrl(url) {
    const s = String(url || '').trim();
    return /^https?:\/\//i.test(s) ? s : '';
  }

  function safeGetStorage(key) {
    try {
      return global.localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function safeSetStorage(key, val) {
    try {
      global.localStorage.setItem(key, val);
    } catch {
      // ignore storage quota / privacy mode errors
    }
  }

  function safeRemoveStorage(key) {
    try {
      global.localStorage.removeItem(key);
    } catch {
      // ignore
    }
  }

  function debounce(fn, waitMs) {
    let timer = null;
    return function debounced() {
      const args = arguments;
      const ctx = this;
      clearTimeout(timer);
      timer = setTimeout(function () {
        fn.apply(ctx, args);
      }, waitMs);
    };
  }

  function formatTime(tsSec) {
    if (!tsSec) return '';
    try {
      return new Date(tsSec * 1000).toLocaleString();
    } catch {
      return '';
    }
  }

  function draftKey(sectionId) {
    return 'wenshu_sec_draft_' + String(sectionId || '');
  }

  function saveDraft(sectionId, text) {
    if (!sectionId) return;
    safeSetStorage(draftKey(sectionId), JSON.stringify({ content: String(text || ''), savedAt: Date.now() }));
  }

  function loadDraft(sectionId) {
    if (!sectionId) return null;
    const raw = safeGetStorage(draftKey(sectionId));
    if (!raw) return null;
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed.content === 'string' ? parsed : null;
    } catch {
      return null;
    }
  }

  function clearDraft(sectionId) {
    if (!sectionId) return;
    safeRemoveStorage(draftKey(sectionId));
  }

  global.WenshuUtils = {
    esc,
    countChars,
    safeUrl,
    safeGetStorage,
    safeSetStorage,
    safeRemoveStorage,
    debounce,
    formatTime,
    draftKey,
    saveDraft,
    loadDraft,
    clearDraft,
  };
})(window);
