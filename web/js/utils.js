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

  function renderPaperPreview(markdown, projectId) {
    const raw = String(markdown || '').replace(/\r\n/g, '\n');
    if (!raw.trim()) {
      return '<div class="empty-hint">正文预览区：在左侧输入文字、表格、公式或插入图片后实时渲染。</div>';
    }
    const codeSlots = [];
    const staged = raw.replace(/```([A-Za-z0-9_+\-]*)\s*\n([\s\S]*?)```/g, function (_m, lang, code) {
      const tok = '\x00CB' + codeSlots.length + '\x00';
      codeSlots.push({ lang: lang || '', code: code || '' });
      return '\n\n' + tok + '\n\n';
    });

    function formatInline(text) {
      let s = esc(text);
      s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
      s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
      s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
      s = s.replace(/\$([^\$\n]{1,120}?)\$/g, function (m, expr) {
        if (/^\d+(?:\.\d+)?$/.test(expr.trim())) return m;
        return '<span class="pv-math-inline">' + expr + '</span>';
      });
      s = s.replace(/\[([1-9]\d*(?:\s*[,，\-–]\s*[1-9]\d*)*)\]/g, function (m, grp) {
        const firstNum = String(grp).match(/\d+/);
        const idx = firstNum ? firstNum[0] : '';
        return '<button type="button" class="pv-cite" data-cite-idx="' + idx + '">' + m + '</button>';
      });
      return s;
    }

    const blocks = staged.split(/\n\s*\n/).map(function (b) { return b.trim(); }).filter(Boolean);
    const out = [];
    blocks.forEach(function (blk) {
      const cb = blk.match(/^\x00CB(\d+)\x00$/);
      if (cb) {
        const slot = codeSlots[Number(cb[1])];
        out.push('<pre class="pv-code"><code>' + esc(slot.code) + '</code></pre>');
        return;
      }
      const eq = blk.match(/^\$\$\s*([\s\S]+?)\s*\$\$\s*(?:\(([^)]+)\))?$/);
      if (eq) {
        out.push(
          '<div class="pv-eq"><div class="pv-eq-body">' + esc(eq[1].trim()) + '</div>' +
          (eq[2] ? '<div class="pv-eq-no">(' + esc(eq[2].trim()) + ')</div>' : '') + '</div>'
        );
        return;
      }
      const img = blk.match(/^!\[(.*?)\]\((.+?)\)$/);
      if (img) {
        const cap = img[1].trim();
        const target = img[2].trim();
        let src = '';
        if (target.startsWith('figure://') && projectId) {
          src = '/api/v1/projects/' + encodeURIComponent(projectId) + '/figures/' + encodeURIComponent(target.slice(9));
        } else if (/^https?:\/\//i.test(target) || target.startsWith('/api/')) {
          src = target;
        }
        if (src) {
          out.push(
            '<figure class="pv-fig"><img src="' + esc(src) + '" alt="' + esc(cap) + '" loading="lazy" />' +
            (cap ? '<figcaption>' + esc(cap) + '</figcaption>' : '') + '</figure>'
          );
        } else {
          out.push('<div class="pv-fig-missing">【图片：' + esc(cap || target) + '】</div>');
        }
        return;
      }
      const lines = blk.split('\n').map(function (l) { return l.trim(); }).filter(Boolean);
      if (lines.length >= 2 && lines.every(function (l) { return l.startsWith('|'); })) {
        const splitRow = function (ln) {
          let t = ln;
          if (t.startsWith('|')) t = t.slice(1);
          if (t.endsWith('|') && !t.endsWith('\\|')) t = t.slice(0, -1);
          const cells = [];
          let buf = '';
          for (let i = 0; i < t.length; i++) {
            if (t[i] === '\\' && t[i + 1] === '|') { buf += '|'; i++; }
            else if (t[i] === '|') { cells.push(buf.trim()); buf = ''; }
            else { buf += t[i]; }
          }
          cells.push(buf.trim());
          return cells;
        };
        const head = splitRow(lines[0]);
        const isSep = /^[\s|:\-]+$/.test(lines[1]);
        const bodyRows = (isSep ? lines.slice(2) : lines.slice(1)).map(splitRow);
        out.push(
          '<div class="pv-table-wrap"><table class="pv-table"><thead><tr>' +
          head.map(function (h) { return '<th>' + formatInline(h) + '</th>'; }).join('') +
          '</tr></thead><tbody>' +
          bodyRows.map(function (row) {
            return '<tr>' + head.map(function (_h, j) { return '<td>' + formatInline(row[j] || '') + '</td>'; }).join('') + '</tr>';
          }).join('') +
          '</tbody></table></div>'
        );
        return;
      }
      if (/^(表|图)\s*\d+/.test(blk) && blk.length < 70) {
        out.push('<p class="pv-cap">' + formatInline(blk) + '</p>');
        return;
      }
      out.push('<p class="pv-p">' + formatInline(blk).replace(/\n/g, '<br/>') + '</p>');
    });
    return out.join('');
  }

  function computeLineDiff(oldText, newText) {
    const a = String(oldText || '').split('\n');
    const b = String(newText || '').split('\n');
    const rows = [];
    const maxLen = Math.max(a.length, b.length);
    for (let i = 0; i < maxLen; i++) {
      const av = i < a.length ? a[i] : null;
      const bv = i < b.length ? b[i] : null;
      if (av === bv) {
        rows.push({ type: 'eq', text: av });
      } else {
        if (av !== null) rows.push({ type: 'del', text: av });
        if (bv !== null) rows.push({ type: 'add', text: bv });
      }
    }
    return rows;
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
    renderPaperPreview,
    computeLineDiff,
  };
})(window);
