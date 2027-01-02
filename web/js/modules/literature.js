/* 文枢 v2.6.1 — 真实文献检索、过滤与文献库表格渲染模块 */
export function createLiteratureModule(ctx) {
  const {
    S, $, $$, esc, safeUrl, api, toast, openModal, refreshSilent
  } = ctx;

  /* ================================================================ Tab 2: Literature */
  function renderLiteratureTab() {
    if (!S.project) return;
    if (!$('#sQuery').value.trim()) $('#sQuery').value = S.project.title || '';

    const selectedRefs = S.references.filter((r) => r.selected);
    $('#refCountBadge').textContent = `${selectedRefs.length} / ${S.references.length} 篇已选`;

    const fYear = Number($('#refFilterYear')?.value || 0);
    const fLang = $('#refFilterLang')?.value || '';
    const fKind = $('#refFilterKind')?.value || '';
    const fHideUnv = !!$('#refFilterHideUnverified')?.checked;
    const isUnverified = (r) => !String(r.authors || '').trim() && (!String(r.year || '').trim() || (!String(r.source || '').trim() && !String(r.url || '').trim()));

    const numbered = [];
    let seq = 0;
    S.references.forEach((r) => {
      numbered.push({ ref: r, num: r.selected ? `[${++seq}]` : '-', unv: isUnverified(r) });
    });
    const visible = numbered.filter(({ ref: r, unv }) => {
      if (fYear && Number(String(r.year || '').slice(0, 4)) < fYear) return false;
      if (fLang && r.lang !== fLang) return false;
      if (fKind && r.kind !== fKind) return false;
      if (fHideUnv && unv) return false;
      return true;
    });

    const tbody = $('#refTableBody');
    if (!visible.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-hint">${S.references.length ? '当前筛选条件下无匹配文献' : '暂无文献，请通过检索或粘贴批量导入'}</td></tr>`;
      return;
    }
    tbody.innerHTML = visible.map(({ ref: r, num, unv }) => {
      const doiUrl = safeUrl(r.doi ? `https://doi.org/${r.doi}` : r.url);
      const doiHtml = r.doi
        ? (doiUrl ? ` · <a href="${esc(doiUrl)}" target="_blank" rel="noopener">DOI: ${esc(r.doi)}</a>` : ` · DOI: ${esc(r.doi)}`)
        : '';
      const vipParts = [];
      if (r.volume || r.issue) vipParts.push(`${r.volume || ''}${r.issue ? `(${r.issue})` : ''}`);
      if (r.pages) vipParts.push(`:${r.pages}`);
      const vipStr = vipParts.length ? ` · ${vipParts.join('')}` : '';
      const absBadge = (r.abstract && String(r.abstract).trim())
        ? '<span class="pill pill-ok" style="margin-left:6px;font-size:10.5px;padding:1px 6px">含摘要</span>'
        : '';
      const unvBadge = unv
        ? '<span class="pill pill-warn" style="margin-left:6px;font-size:10.5px;padding:1px 6px">待核验</span>'
        : '';
      return `<tr>
        <td><input type="checkbox" data-rtog="${esc(r.id)}" ${r.selected ? 'checked' : ''} /></td>
        <td><strong>${num}</strong></td>
        <td>
          <div style="font-weight:600">${esc(r.title)}${absBadge}${unvBadge}</div>
          <div class="muted" style="font-size:12px">${esc(r.authors || '未知作者')} · ${esc(r.source || '')}${esc(vipStr)} ${esc(r.kind || '')}${doiHtml}</div>
        </td>
        <td>${esc(r.year || '-')}</td>
        <td><span class="pill pill-muted">${esc(r.origin || 'local')}</span></td>
        <td style="white-space:nowrap">
          <button class="btn btn-xs btn-ghost" data-rmove="${esc(r.id)}" data-dir="-1" title="上移">↑</button>
          <button class="btn btn-xs btn-ghost" data-rmove="${esc(r.id)}" data-dir="1" title="下移">↓</button>
          <button class="btn btn-xs btn-ghost" data-redit="${esc(r.id)}">编辑</button>
          <button class="btn btn-xs btn-ghost" data-rdel="${esc(r.id)}">删除</button>
        </td>
      </tr>`;
    }).join('');
    $$('[data-rtog]', tbody).forEach((chk) => {
      chk.addEventListener('change', async () => {
        try {
          await api(`/api/v1/references/${chk.dataset.rtog}`, { method: 'PATCH', body: { selected: chk.checked } });
          await refreshSilent(S.project.id);
        } catch (e) { toast(e.message, true); }
      });
    });
    $$('[data-rmove]', tbody).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const idx = S.references.findIndex((x) => x.id === btn.dataset.rmove);
        const dir = Number(btn.dataset.dir);
        const to = idx + dir;
        if (idx < 0 || to < 0 || to >= S.references.length) return;
        const ids = S.references.map((x) => x.id);
        [ids[idx], ids[to]] = [ids[to], ids[idx]];
        try {
          await api(`/api/v1/projects/${S.project.id}/references/order`, { method: 'PUT', body: { ids } });
          await refreshSilent(S.project.id);
        } catch (e) { toast(e.message, true); }
      });
    });
    $$('[data-redit]', tbody).forEach((btn) => {
      btn.addEventListener('click', () => {
        const r = S.references.find((x) => x.id === btn.dataset.redit);
        if (!r) return;
        S.editingRefId = r.id;
        $('#erTitle').value = r.title || '';
        $('#erAuthors').value = r.authors || '';
        $('#erSource').value = r.source || '';
        $('#erYear').value = r.year || '';
        $('#erKind').value = r.kind || '学术期刊';
        $('#erVolume').value = r.volume || '';
        $('#erIssue').value = r.issue || '';
        $('#erPages').value = r.pages || '';
        $('#erDoi').value = r.doi || '';
        $('#erUrl').value = r.url || '';
        $('#erAbstract').value = r.abstract || '';
        openModal('modalEditRef');
      });
    });
    $$('[data-rdel]', tbody).forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/v1/references/${btn.dataset.rdel}`, { method: 'DELETE' });
          await refreshSilent(S.project.id);
          toast('已删除文献');
        } catch (e) { toast(e.message, true); }
      });
    });
  }

  function renderSearchResults() {
    const box = $('#searchResults');
    const sources = S.searchSources || {};
    const failedSrc = Object.entries(sources).filter(([, st]) => st && ['rate_limited', 'timeout', 'error'].includes(st.status));
    const statusBanner = failedSrc.length
      ? `<div class="banner-warn" style="margin-bottom:8px;font-size:12px">⚠️ 部分学术数据源异常：${failedSrc.map(([k, st]) => `${esc(k)}（${st.status === 'rate_limited' ? '触发限流 429' : (st.status === 'timeout' ? '连接超时' : esc(st.error || '请求失败'))}）`).join('、')}。${S.searchResults.length ? '以下为可用来源返回的结果。' : '请稍后点击检索重试，或使用知网批量导入。'}</div>`
      : '';
    if (!S.searchResults.length) {
      box.innerHTML = statusBanner || '<div class="empty-hint">未检索到匹配结果</div>';
      return;
    }
    box.innerHTML = statusBanner + S.searchResults.map((it, idx) => {
      const link = safeUrl(it.doi ? `https://doi.org/${it.doi}` : it.url);
      const titleHtml = link ? `<a href="${esc(link)}" target="_blank" rel="noopener">${esc(it.title)}</a>` : esc(it.title);
      return `<div class="s-item">
        <div style="min-width:0;flex:1">
          <div class="s-item-title">${titleHtml}</div>
          <div class="s-item-meta">${esc(it.authors || '')} · ${esc(it.source || '')} (${esc(it.year || '-')}) · 引用 ${it.cites === null || it.cites === undefined ? '未知' : it.cites} · ${esc(it.origin || '')}</div>
          ${it.abstract ? `<div class="s-item-abs">${esc(it.abstract.slice(0, 220))}${it.abstract.length > 220 ? '…' : ''}</div>` : ''}
        </div>
        <button class="btn btn-sm btn-primary" data-sadd="${idx}" style="align-self:flex-start;white-space:nowrap">+ 入库</button>
      </div>`;
    }).join('');
    $$('[data-sadd]', box).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const it = S.searchResults[Number(btn.dataset.sadd)];
        try {
          const res = await api(`/api/v1/projects/${S.project.id}/references`, { method: 'POST', body: { items: [{ ...it, selected: true }] } });
          btn.disabled = true;
          btn.textContent = res.added ? '已入库' : '已存在';
          await refreshSilent(S.project.id);
        } catch (e) { toast(e.message, true); }
      });
    });
  }



  return { renderLiteratureTab, renderReferences: renderLiteratureTab, renderSearchResults };
}
