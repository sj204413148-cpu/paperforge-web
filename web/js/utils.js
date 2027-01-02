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
    const debounced = function () {
      const args = arguments;
      const ctx = this;
      clearTimeout(timer);
      timer = setTimeout(function () {
        timer = null;
        fn.apply(ctx, args);
      }, waitMs);
    };
    debounced.cancel = function () {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    };
    return debounced;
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

  function saveDraft(sectionId, textOrFields, baseOrFields) {
    if (!sectionId) return;
    const isObj = textOrFields && typeof textOrFields === 'object';
    const content = isObj ? String(textOrFields.content ?? '') : String(textOrFields ?? '');
    const payload = { content, savedAt: Date.now() };
    if (isObj) {
      if (typeof textOrFields.heading === 'string') payload.heading = textOrFields.heading;
      if (textOrFields.target_words !== undefined && textOrFields.target_words !== null) {
        payload.target_words = Number(textOrFields.target_words) || 600;
      }
      if (typeof textOrFields.intent === 'string') payload.intent = textOrFields.intent;
    }
    if (baseOrFields && typeof baseOrFields === 'object') {
      payload.baseContent = String(baseOrFields.content ?? '');
      payload.baseHeading = String(baseOrFields.heading ?? '');
      payload.baseTargetWords = Number(baseOrFields.target_words) || 600;
      payload.baseIntent = String(baseOrFields.intent ?? '');
    } else if (typeof baseOrFields === 'string') {
      payload.baseContent = baseOrFields;
    }
    safeSetStorage(draftKey(sectionId), JSON.stringify(payload));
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
      // 1. Extract inline code spans FIRST so brackets/asterisks inside `...` are never mangled
      const codeSlots = [];
      let s = String(text || '').replace(/`([^`\n]+)`/g, function (_m, code) {
        const tok = '\x00IC' + codeSlots.length + '\x00';
        codeSlots.push('<code>' + esc(code) + '</code>');
        return tok;
      });
      // 2. Extract inline math expressions ($...$, ignoring bare currency like $100)
      const mathSlots = [];
      s = s.replace(/\$([^\$\n]{1,120}?)\$/g, function (m, expr) {
        if (/^\d+(?:\.\d+)?$/.test(expr.trim())) return m;
        const tok = '\x00IM' + mathSlots.length + '\x00';
        mathSlots.push('<span class="pv-math-inline">' + esc(expr) + '</span>');
        return tok;
      });
      // 3. Escape & format remaining plain prose
      s = esc(s);
      s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
      s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
      // Distinguish programming subscripts (a[2], arr[1], A[1]) from academic proper-noun citations (ResNet[2], BERT[1,3])
      s = s.replace(/\[([1-9]\d*(?:\s*[,，\-–]\s*[1-9]\d*)*)\]/g, function (m, grp, offset, full) {
        const before = full.slice(0, offset);
        const idm = before.match(/(\.?[A-Za-z_][A-Za-z0-9_]*)$/);
        if (idm) {
          const ident = idm[1];
          const rawIdent = ident.startsWith('.') ? ident.slice(1) : ident;
          const isSubscript = (
            ident.startsWith('.') ||
            rawIdent.length === 1 ||
            rawIdent.includes('_') ||
            /[A-Za-z]\d+$/.test(rawIdent) ||
            rawIdent === rawIdent.toLowerCase()
          );
          if (isSubscript) return m;
        }
        const nums = [];
        String(grp).split(/[,，]/).forEach(function (part) {
          const p = part.trim();
          const rng = p.split(/[\-–]/);
          if (rng.length === 2 && /^\d+$/.test(rng[0].trim()) && /^\d+$/.test(rng[1].trim())) {
            const a = Number(rng[0].trim());
            const b = Number(rng[1].trim());
            if (a >= 1 && b >= a && b - a <= 50) {
              for (let k = a; k <= b; k++) nums.push(k);
            }
          } else if (/^\d+$/.test(p) && Number(p) >= 1) {
            nums.push(Number(p));
          }
        });
        const uniq = Array.from(new Set(nums));
        const idx = uniq.length ? uniq[0] : '';
        return '<button type="button" class="pv-cite" data-cite-idx="' + idx + '" data-cite-nums="' + uniq.join(',') + '">' + m + '</button>';
      });
      // 4. Restore math and code placeholders
      s = s.replace(/\x00IM(\d+)\x00/g, function (_m, i) { return mathSlots[Number(i)] || ''; });
      s = s.replace(/\x00IC(\d+)\x00/g, function (_m, i) { return codeSlots[Number(i)] || ''; });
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
    // Fast O(N) trim of common prefix and suffix
    let start = 0;
    while (start < a.length && start < b.length && a[start] === b[start]) start++;
    let endA = a.length;
    let endB = b.length;
    while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
      endA--;
      endB--;
    }

    const prefix = a.slice(0, start).map(function (t) { return { type: 'eq', text: t }; });
    const suffix = a.slice(endA).map(function (t) { return { type: 'eq', text: t }; });
    const midA = a.slice(start, endA);
    const midB = b.slice(start, endB);
    const m = midA.length;
    const n = midB.length;
    const mid = [];

    if (m === 0) {
      midB.forEach(function (t) { mid.push({ type: 'add', text: t }); });
    } else if (n === 0) {
      midA.forEach(function (t) { mid.push({ type: 'del', text: t }); });
    } else if (m * n > 400000) {
      // Guardrail for huge texts: fall back to chunked delete/add for the middle window only
      midA.forEach(function (t) { mid.push({ type: 'del', text: t }); });
      midB.forEach(function (t) { mid.push({ type: 'add', text: t }); });
    } else {
      // Standard LCS dynamic programming
      const dp = new Array(m + 1);
      for (let i = 0; i <= m; i++) dp[i] = new Int32Array(n + 1);
      for (let i = m - 1; i >= 0; i--) {
        for (let j = n - 1; j >= 0; j--) {
          if (midA[i] === midB[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
          else dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
        }
      }
      let i = 0;
      let j = 0;
      while (i < m && j < n) {
        if (midA[i] === midB[j]) {
          mid.push({ type: 'eq', text: midA[i] });
          i++;
          j++;
        } else if (dp[i + 1][j] >= dp[i][j + 1]) {
          mid.push({ type: 'del', text: midA[i] });
          i++;
        } else {
          mid.push({ type: 'add', text: midB[j] });
          j++;
        }
      }
      while (i < m) { mid.push({ type: 'del', text: midA[i++] }); }
      while (j < n) { mid.push({ type: 'add', text: midB[j++] }); }
    }
    return prefix.concat(mid, suffix);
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
