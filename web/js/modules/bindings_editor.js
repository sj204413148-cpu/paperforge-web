/* 文枢 v2.6.1 — 写作、审稿、导出、划词微调、草稿恢复与快捷操作事件绑定模块 */
export function bindEditorAndExportEvents(ctx) {
  const {
    S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb,
    uiConfirm, uiPrompt, uiChoice,
    countChars, recommendedWordsFor, loadProjects, loadProject, refreshSilent, refreshMe,
    loadQuality, loadActivities, startRun, collectEditorDraft,
    renderReferences, renderSearchResults, refreshEditorPreview, renderExportChecklistAndHistory,
    openModeB, submitModeB, openCreditsModal, loadAdminRedeemCodes, copyText,
  } = ctx;

      // Tab 2: Literature
    $('#btnRunLit').addEventListener('click', () => startRun(['literature'], { respect_user_selection: false }));
    $('#btnModeBLit').addEventListener('click', () => openModeB('literature'));
    $('#btnOpenPaste').addEventListener('click', () => { $('#pasteText').value = ''; openModal('modalPaste'); });
    $('#btnCnkiImportShortcut')?.addEventListener('click', () => { $('#pasteText').value = ''; openModal('modalPaste'); });
    $$('[data-cnki-jump]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const kw = ($('#sQuery')?.value || '').trim() || (S.project?.title || '').trim();
        const enc = encodeURIComponent(kw);
        const site = btn.dataset.cnkiJump;
        const urls = {
          cnki: { name: '知网 CNKI', url: kw ? `https://kns.cnki.net/kns8s/defaultresult/index?korder=SU&kw=${enc}` : 'https://kns.cnki.net/kns8s/search' },
          wanfang: { name: '万方数据', url: kw ? `https://s.wanfangdata.com.cn/paper?q=${enc}` : 'https://s.wanfangdata.com.cn/paper' },
          cqvip: { name: '维普网', url: kw ? `https://www.cqvip.com/search?k=${enc}` : 'https://www.cqvip.com/' },
          baidu: { name: '百度学术', url: kw ? `https://xueshu.baidu.com/s?wd=${enc}` : 'https://xueshu.baidu.com/' },
        };
        const target = urls[site];
        if (!target) return;
        if (kw && navigator.clipboard?.writeText) {
          navigator.clipboard.writeText(kw).catch(() => {});
        }
        window.open(target.url, '_blank', 'noopener,noreferrer');
        toast(`已打开${target.name}${kw ? '（已复制检索词防登录丢词）' : ''} → 勾选导出 RefWorks / GB/T 7714 后回来导入`);
      });
    });
    $('#pasteFileInput')?.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file || !S.project) return;
      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/references/import-file`, { method: 'POST', formData: fd });
        closeModal('modalPaste');
        await refreshSilent(S.project.id);
        const absTip = res.with_abstract ? `，含摘要 ${res.with_abstract} 篇` : '';
        const ignTip = res.ignored_lines ? `（已自动忽略 ${res.ignored_lines} 条无效格式行）` : '';
        toast(`已识别 ${res.format}：解析 ${res.parsed} 条，新增 ${res.added} 篇${absTip}${ignTip}`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.value = '';
      }
    });
    $('#btnCopyGbt')?.addEventListener('click', async () => {
      if (!S.project) return;
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/references/gbt7714?selected_only=true`);
        if (!res.count) {
          toast('暂无已勾选文献可复制', true);
          return;
        }
        await copyText(res.text, `已复制 ${res.count} 条 GB/T 7714—2015 规范清单`);
        const warnCount = (res.items || []).filter((it) => (it.warnings || []).length > 0).length;
        if (warnCount > 0) {
          setTimeout(() => toast(`提示：其中 ${warnCount} 条存在缺作者/年份/页码，建议导出前核对`, false), 3200);
        }
      } catch (err) {
        toast(err.message, true);
      }
    });
    $('#btnSubmitPaste').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/references/paste`, {
          method: 'POST', body: { text: $('#pasteText').value, origin: 'paste' },
        });
        closeModal('modalPaste');
        await refreshSilent(S.project.id);
        const fmt = res.format ? `【${res.format}】` : '';
        const absTip = res.with_abstract ? `，含摘要 ${res.with_abstract} 篇` : '';
        const ignTip = res.ignored_lines ? `（已自动忽略 ${res.ignored_lines} 条无效格式行）` : '';
        toast(`${fmt}解析 ${res.parsed} 条，新增入库 ${res.added} 篇${absTip}${ignTip}`);
      } catch (e) { toast(e.message, true); }
    });
    $('#btnToggleManualRef').addEventListener('click', () => $('#manualRefForm').classList.toggle('hidden'));
    $('#btnCancelManualRef').addEventListener('click', () => $('#manualRefForm').classList.add('hidden'));
    $('#btnSaveManualRef').addEventListener('click', async () => {
      if (!S.project) return;
      const title = $('#mrTitle').value.trim();
      if (title.length < 2) { toast('请填写文献题名', true); return; }
      try {
        await api(`/api/v1/projects/${S.project.id}/references`, {
          method: 'POST',
          body: {
            items: [{
              title,
              authors: $('#mrAuthors').value.trim(),
              source: $('#mrSource').value.trim(),
              year: $('#mrYear').value.trim(),
              kind: $('#mrKind').value,
              volume: $('#mrVolume').value.trim(),
              issue: $('#mrIssue').value.trim(),
              pages: $('#mrPages').value.trim(),
              doi: $('#mrDoi').value.trim(),
              selected: true,
              origin: 'custom',
            }],
          },
        });
        ['#mrTitle', '#mrAuthors', '#mrSource', '#mrYear', '#mrVolume', '#mrIssue', '#mrPages', '#mrDoi'].forEach((s) => { $(s).value = ''; });
        $('#manualRefForm').classList.add('hidden');
        await refreshSilent(S.project.id);
        toast('已添加文献');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnSearchLit').addEventListener('click', async () => {
      const q = $('#sQuery').value.trim();
      if (!q) { toast('请输入检索词', true); return; }
      $('#searchResults').innerHTML = '<div class="empty-hint">正在检索真实学术数据库…</div>';
      try {
        const res = await api('/api/v1/search', {
          method: 'POST',
          body: {
            query: q,
            lang: $('#sLang').value || null,
            kind: $('#sKind').value || null,
            year_from: $('#sYearFrom').value ? Number($('#sYearFrom').value) : null,
            year_to: $('#sYearTo').value ? Number($('#sYearTo').value) : null,
            limit: 20,
          },
        });
        S.searchResults = res.items || [];
        S.searchSources = res.sources || {};
        renderSearchResults();
      } catch (e) {
        $('#searchResults').innerHTML = `<div class="empty-hint">${esc(e.message)}</div>`;
      }
    });


    // Tab 3: Write
    $('#btnWriteEmpty').addEventListener('click', () => startRun(['write'], {
      only_empty: true, group_size: Number($('#wGroupSize').value) || 2,
    }));
    $('#btnWriteAll').addEventListener('click', () => startRun(['write'], {
      only_empty: false, group_size: Number($('#wGroupSize').value) || 2,
    }));
    $('#btnRetryCurrentSection')?.addEventListener('click', () => {
      if (!S.selectedSecId) { toast('请先选择要重试的章节', true); return; }
      startRun(['write'], { only_empty: false, group_size: 1, section_ids: [S.selectedSecId] });
    });
    const mTip = $('#mobileWriteTip');
    try {
      if (mTip && sessionStorage.getItem('ws_hide_mobile_write_tip') === '1') mTip.classList.add('hidden');
    } catch {}
    $('#btnDismissMobileWriteTip')?.addEventListener('click', () => {
      mTip?.classList.add('hidden');
      try { sessionStorage.setItem('ws_hide_mobile_write_tip', '1'); } catch {}
    });
    $('#btnModeBWrite').addEventListener('click', () => openModeB('write'));
    const saveDraftDebounced = (U.debounce ? U.debounce : (fn) => fn)((sid, draftObj, baseObj) => {
      if (sid && U.saveDraft) U.saveDraft(sid, draftObj, baseObj);
    }, 350);
    const getSecBase = (sid) => {
      const s = S.sections.find((x) => x.id === sid);
      return s ? {
        content: s.content || '',
        heading: s.heading || '',
        target_words: Number(s.target_words) || 600,
        intent: s.intent || '',
      } : { content: '', heading: '', target_words: 600, intent: '' };
    };
    const markSecDirty = () => {
      S.secEditSeq = (S.secEditSeq || 0) + 1;
      S.secDirty = true;
      $('#seUnsavedBadge')?.classList.remove('hidden');
      const hint = $('#seDraftHint');
      if (hint) hint.textContent = '有未保存修改（已自动暂存本地草稿）';
      if (S.selectedSecId) {
        saveDraftDebounced(S.selectedSecId, collectEditorDraft(), getSecBase(S.selectedSecId));
      }
    };
    ['#seHeading', '#seTargetWords', '#seIntent'].forEach((sel) => {
      $(sel)?.addEventListener('input', () => {
        markSecDirty();
        if ($('#seAutoSave')?.checked) autoSaveSectionDebounced();
      });
    });
    const refreshPreviewDebounced = (U.debounce ? U.debounce : (fn) => fn)(() => {
      refreshEditorPreview();
    }, 180);
    const updateCharCountDebounced = (U.debounce ? U.debounce : (fn) => fn)(() => {
      const el = $('#seContent');
      if (el && $('#seCharCount')) $('#seCharCount').textContent = `${countChars(el.value)} 字`;
    }, 80);
    $('#seContent').addEventListener('input', () => {
      markSecDirty();
      updateCharCountDebounced();
      refreshPreviewDebounced();
      if ($('#seAutoSave')?.checked) autoSaveSectionDebounced();
    });
    const saveCurrentSection = async (silent = false) => {
      if (!S.selectedSecId) return false;
      const savingSid = S.selectedSecId;
      const reqSeq = S.secEditSeq || 0;
      const sent = collectEditorDraft();
      autoSaveSectionDebounced.cancel?.();
      try {
        await api(`/api/v1/sections/${savingSid}`, {
          method: 'PATCH',
          body: {
            heading: sent.heading.trim(),
            target_words: Number(sent.target_words) || 600,
            intent: sent.intent.trim(),
            content: sent.content,
          },
        });
        // Update local section record in-place WITHOUT clobbering newer in-flight editor text (UX-01)
        const secIdx = S.sections.findIndex((s) => s.id === savingSid);
        if (secIdx >= 0) {
          S.sections[secIdx] = {
            ...S.sections[secIdx],
            heading: sent.heading.trim(),
            target_words: Number(sent.target_words) || 600,
            intent: sent.intent.trim(),
            content: sent.content,
          };
          const navBtn = document.querySelector(`.sec-nav-item[data-sid="${savingSid}"] .muted`);
          if (navBtn) navBtn.textContent = `${countChars(sent.content)}/${Number(sent.target_words) || 600}`;
        }
        const stillCurrent = S.selectedSecId === savingSid;
        const noNewEdits = (S.secEditSeq || 0) === reqSeq;
        if (stillCurrent && noNewEdits) {
          saveDraftDebounced.cancel?.();
          U.clearDraft?.(savingSid);
          S.secDirty = false;
          $('#seUnsavedBadge')?.classList.add('hidden');
          const hint = $('#seDraftHint');
          if (hint) hint.textContent = silent ? '已自动保存' : '已保存';
        } else if (stillCurrent) {
          // Newer keystrokes arrived while PATCH was in flight — keep them & schedule follow-up save!
          if (U.saveDraft) U.saveDraft(savingSid, collectEditorDraft(), sent);
          S.secDirty = true;
          $('#seUnsavedBadge')?.classList.remove('hidden');
          const hint = $('#seDraftHint');
          if (hint) hint.textContent = '有更新的未保存修改（已暂存本地草稿）';
          if ($('#seAutoSave')?.checked) autoSaveSectionDebounced();
        }
        if (!silent) toast('章节已保存（已自动保留历史快照）');
        return true;
      } catch (e) {
        if (!silent) toast(e.message, true);
        return false;
      }
    };
    const autoSaveSectionDebounced = (U.debounce ? U.debounce : (fn) => fn)(() => {
      if (S.secDirty && S.selectedSecId) saveCurrentSection(true);
    }, 3000);
    $('#btnSaveSection').addEventListener('click', () => saveCurrentSection(false));
    $('#btnInsertFormula')?.addEventListener('click', () => {
      const ta = $('#seContent');
      const snippet = '\n\n$$ y = \\alpha x^2 + \\beta x + \\epsilon $$\n\n';
      const start = typeof ta.selectionStart === 'number' ? ta.selectionStart : ta.value.length;
      const end = typeof ta.selectionEnd === 'number' ? ta.selectionEnd : start;
      ta.value = ta.value.slice(0, start) + snippet + ta.value.slice(end);
      ta.dispatchEvent(new Event('input'));
      ta.focus();
      toast('已插入公式模板，导出 Word 时自动居中编号');
    });
    $('#secFigureInput')?.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file || !S.project) return;
      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/figures`, { method: 'POST', formData: fd });
        const ta = $('#seContent');
        const snippet = `\n\n${res.markdown}\n\n`;
        const start = typeof ta.selectionStart === 'number' ? ta.selectionStart : ta.value.length;
        const end = typeof ta.selectionEnd === 'number' ? ta.selectionEnd : start;
        ta.value = ta.value.slice(0, start) + snippet + ta.value.slice(end);
        ta.dispatchEvent(new Event('input'));
        toast('图片已安全上传并插入正文（导出 Word 自动图题编号）');
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.value = '';
      }
    });
    $('#btnSecHistory')?.addEventListener('click', async () => {
      if (!S.selectedSecId) return;
      try {
        const list = await api(`/api/v1/sections/${S.selectedSecId}/revisions?limit=8`);
        const box = $('#secHistoryList');
        const reasonMap = {
          manual: '手动保存前',
          ai_write: 'AI 写作覆盖前',
          ai_edit: 'AI 统合覆盖前',
          before_restore: '回滚前备份',
        };
        if (!list.length) {
          box.innerHTML = '<div class="empty-hint">暂无历史快照（后续保存或 AI 重写会自动留存）</div>';
        } else {
          box.innerHTML = list.map((rv) => `
            <div class="rev-item">
              <div class="rev-item-head">
                <div>
                  <span class="pill pill-muted">${esc(reasonMap[rv.reason] || rv.reason)}</span>
                  <span class="muted" style="font-size:11.5px;margin-left:6px">${esc(U.formatTime ? U.formatTime(rv.created_at) : '')} · ${countChars(rv.content)} 字</span>
                </div>
                <button class="btn btn-xs btn-primary" data-rev-restore="${esc(rv.id)}" type="button">恢复此版本</button>
              </div>
              <pre>${esc((rv.content || '').slice(0, 320))}${(rv.content || '').length > 320 ? '…' : ''}</pre>
            </div>
          `).join('');
          $$('[data-rev-restore]', box).forEach((btn) => {
            btn.addEventListener('click', async () => {
              if (!(await uiConfirm('确认恢复该历史版本？当前内容会先自动备份。', { title: '恢复历史版本', okText: '确认恢复' }))) return;
              try {
                await api(`/api/v1/sections/${S.selectedSecId}/revisions/${btn.dataset.revRestore}/restore`, { method: 'POST' });
                U.clearDraft?.(S.selectedSecId);
                S.secDirty = false;
                closeModal('modalSecHistory');
                await refreshSilent(S.project.id);
                toast('已恢复所选历史版本');
              } catch (err) { toast(err.message, true); }
            });
          });
        }
        openModal('modalSecHistory');
      } catch (err) { toast(err.message, true); }
    });
    $('#btnRewriteSection').addEventListener('click', () => {
      if (!S.selectedSecId) return;
      startRun(['write'], { section_ids: [S.selectedSecId], group_size: 1 });
    });
    $('#btnSaveAbstract').addEventListener('click', async () => {
      if (!S.project) return;
      if (S.secDirty && S.selectedSecId) {
        await saveCurrentSection(true);
      }
      try {
        await api(`/api/v1/projects/${S.project.id}`, {
          method: 'PATCH',
          body: {
            abstract: {
              abstract_zh: $('#absZh').value,
              keywords_zh: $('#kwZh').value,
              abstract_en: $('#absEn').value,
              keywords_en: $('#kwEn').value,
            },
          },
        });
        await refreshSilent(S.project.id);
        toast('摘要已保存');
      } catch (e) { toast(e.message, true); }
    });

    // Tab 4: Review
    $('#btnRefreshQuality').addEventListener('click', loadQuality);
    $('#btnRunReview').addEventListener('click', () => startRun(['review']));
    $('#btnModeBReview').addEventListener('click', () => openModeB('review'));
    $('#btnFixTerms').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/fix-terms`, { method: 'POST' });
        await refreshSilent(S.project.id);
        await loadQuality();
        toast(`已统一 ${res.replacements} 处术语（涉及 ${res.modified_sections} 节）`);
      } catch (e) { toast(e.message, true); }
    });
    $('#btnRenumber').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/renumber`, { method: 'POST' });
        await refreshSilent(S.project.id);
        await loadQuality();
        toast(`清理越界章节 ${res.bad_citation_sections} 处，引用重排：${res.renumber?.changed ? '已完成' : '无需调整'}`);
      } catch (e) { toast(e.message, true); }
    });

    // Tab 5: Export
    $('#btnRunEdit').addEventListener('click', () => startRun(['edit']));
    $('#btnModeBEdit').addEventListener('click', () => openModeB('edit'));
    const doExport = async (format) => {
      if (!S.project) return;
      const chosenTemplate = $('#expTemplate').value;
      if (S.secDirty) {
        const savedOk = await saveCurrentSection(true);
        if (!savedOk && !(await uiConfirm('当前章节自动保存失败，导出可能不包含未保存草稿。是否继续？', { title: '导出前提示', okText: '仍要导出' }))) return;
        if ($('#expTemplate')) $('#expTemplate').value = chosenTemplate;
      }
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/export`, {
          method: 'POST', body: { format, template: chosenTemplate },
        });
        if (res.can_export === false && (res.warnings || []).length) {
          toast(`已作为草稿导出 v${res.version}（仍有阻断问题：${res.warnings[0]}）`, true);
        } else if ((res.missing_figures || []).length) {
          toast(`已导出 ${format.toUpperCase()} v${res.version}（缺图 ${res.missing_figures.length} 处，已插入占位）`, true);
        } else {
          toast(`已导出 ${format.toUpperCase()} v${res.version}`);
        }
        $('#exportResult').textContent = `导出成功：v${res.version} ${format.toUpperCase()}（模板：${res.template_used || chosenTemplate}，${res.size} bytes，${res.chars} 字，${res.references} 篇文献）`;
        if (S.project) {
          S.project.meta = { ...(S.project.meta || {}), export_history: res.export_history || [] };
        }
        renderExportChecklistAndHistory(res.delivery_checklist || null);
        const a = document.createElement('a');
        a.href = res.download;
        a.click();
      } catch (e) { toast(e.message, true); }
    };
    $('#btnExportDocx').addEventListener('click', () => doExport('docx'));
    $('#btnExportMd').addEventListener('click', () => doExport('md'));
    $('#btnExportMdZip')?.addEventListener('click', () => doExport('md_zip'));
    $('#btnRefreshLogs').addEventListener('click', loadActivities);

    // Mode B submit & mode switch
    $('#btnSubmitModeB').addEventListener('click', submitModeB);
    $('#modeBPromptMode')?.addEventListener('change', () => {
      if (S.modeBStage) openModeB(S.modeBStage, $('#modeBPromptMode').value);
    });

    // v2.6: Project search & pagination
    const searchProjDebounced = (U.debounce ? U.debounce : (fn) => fn)(() => loadProjects(), 300);
    $('#projSearchInput')?.addEventListener('input', (e) => {
      S.projQuery = e.target.value.trim();
      searchProjDebounced();
    });
    $('#btnLoadMoreProj')?.addEventListener('click', () => loadProjects({ append: true }));

    // v2.6: Reference local filter bar
    ['#refFilterYear', '#refFilterLang', '#refFilterKind', '#refFilterHideUnverified'].forEach((sel) => {
      $(sel)?.addEventListener('input', renderReferences);
      $(sel)?.addEventListener('change', renderReferences);
    });

    // v2.6: Editor mode toggle (edit / split / preview) & Ctrl+S shortcut
    $$('.editor-mode-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        S.editorMode = btn.dataset.emode || 'edit';
        $$('.editor-mode-btn').forEach((b) => b.classList.toggle('active', b === btn));
        const wrap = $('#seSplitWrap');
        if (wrap) wrap.className = `editor-split-box mode-${S.editorMode}`;
        refreshEditorPreview();
      });
    });
    document.addEventListener('keydown', (ev) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 's' && S.activeTab === 'write' && S.selectedSecId) {
        ev.preventDefault();
        saveCurrentSection(false);
      }
    });
    document.addEventListener('click', () => $('#citePopover')?.classList.add('hidden'));

    // v2.6: Inline selection polish + Diff modal (scoped to origin project/section/baseContent)
    const runPolish = async (pctx) => {
      try {
        toast('正在生成局部改写建议…');
        const res = await api(`/api/v1/sections/${pctx.sid}/polish`, {
          method: 'POST',
          body: {
            selected_text: pctx.selectedText,
            action: pctx.action,
            instruction: pctx.instruction || '',
            context_before: pctx.before,
            context_after: pctx.after,
          },
        });
        const isTrunc = !!res.truncated || String(res.finish_reason || '').toLowerCase() === 'length';
        S.polishCtx = { ...pctx, revised: res.revised, truncated: isTrunc };
        const diffRows = U.computeLineDiff ? U.computeLineDiff(pctx.selectedText, res.revised) : [];
        const targetMismatch = (S.project?.id !== pctx.pid || S.selectedSecId !== pctx.sid);
        const truncWarn = isTrunc ? ' · ⚠️ 输出因长度上限被截断，已禁止直接替换（请缩小选区或重试）' : '';
        const moveWarn = targetMismatch ? ' · ⚠️ 你已切换了章节或论文，采纳替换已锁定，可先切回原章节' : '';
        $('#polishDiffMeta').textContent = `原稿：${pctx.heading || '当前章节'} · 模型：${res.model} · 用量 ${res.total_tokens || 0} tokens${res.credits_used ? ` · 消耗 ${res.credits_used} 积分` : ''}${truncWarn}${moveWarn}`;
        $('#polishDiffBody').innerHTML = diffRows.map((r) => `<div class="diff-row ${r.type}">${esc(r.text)}</div>`).join('');
        const acceptBtn = $('#btnPolishAccept');
        if (acceptBtn) acceptBtn.disabled = isTrunc || targetMismatch;
        openModal('modalPolishDiff');
        if (isWeb()) refreshMe().catch(() => {});
      } catch (e) { toast(e.message, true); }
    };
    $$('[data-polish]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!S.selectedSecId || !S.project) return;
        const ta = $('#seContent');
        const start = typeof ta.selectionStart === 'number' ? ta.selectionStart : 0;
        const end = typeof ta.selectionEnd === 'number' ? ta.selectionEnd : 0;
        const selected = ta.value.slice(start, end).trim();
        if (!selected) { toast('请先在正文框中选中一段文字', true); return; }
        const action = btn.dataset.polish;
        let instruction = '';
        if (action === 'custom') {
          instruction = (await uiPrompt('请输入改写要求或导师批注：', '', { title: '按批注改写', okText: '开始改写', placeholder: '例如：补充量化对比论证，语气更学术' })) || '';
          if (!instruction.trim()) return;
        }
        runPolish({
          pid: S.project.id,
          sid: S.selectedSecId,
          heading: $('#seHeading')?.value || '',
          baseContent: ta.value,
          start,
          end,
          selectedText: ta.value.slice(start, end),
          action,
          instruction,
          before: ta.value.slice(Math.max(0, start - 300), start),
          after: ta.value.slice(end, end + 300),
        });
      });
    });
    $('#btnPolishCopy')?.addEventListener('click', () => {
      if (S.polishCtx?.revised) copyText(S.polishCtx.revised, '已复制改写建议');
    });
    $('#btnPolishRetry')?.addEventListener('click', () => { if (S.polishCtx) runPolish(S.polishCtx); });
    $('#btnPolishAccept')?.addEventListener('click', () => {
      const pctx = S.polishCtx;
      if (!pctx) return;
      if (pctx.truncated) {
        toast('该改写结果因长度截断不完整，请重新生成或缩小选区', true);
        return;
      }
      if (S.project?.id !== pctx.pid || S.selectedSecId !== pctx.sid) {
        toast('当前已切换论文或章节，已阻止误写！请切回原章节或仅复制建议文本。', true);
        return;
      }
      const ta = $('#seContent');
      if (ta.value !== pctx.baseContent) {
        toast('原文在润色期间已被修改，已阻止覆盖！请复制建议手动粘贴。', true);
        return;
      }
      ta.value = ta.value.slice(0, pctx.start) + pctx.revised + ta.value.slice(pctx.end);
      ta.dispatchEvent(new Event('input'));
      closeModal('modalPolishDiff');
      toast('已采纳替换（请点击保存或等待自动保存）');
    });

    // v2.6: Draft recovery (truncated continue / pending apply / clear single draft by ID)
    $('#btnContinueTruncated')?.addEventListener('click', async () => {
      const rawTrunc = (S.project?.meta || {}).truncated_drafts || [];
      const trunc = Array.isArray(rawTrunc)
        ? rawTrunc
        : Object.entries(rawTrunc).map(([k, v]) => ({ id: k, task_id: k, ...(v || {}) }));
      if (!trunc.length || !S.project) return;
      const item = trunc[trunc.length - 1];
      const secIds = Array.isArray(item.section_ids) && item.section_ids.length
        ? item.section_ids
        : (item.section_id ? [item.section_id] : (S.selectedSecId ? [S.selectedSecId] : []));
      const sid = item.section_id || secIds[0] || S.selectedSecId;
      if (!sid) { toast('找不到对应章节', true); return; }
      try {
        toast('正在无缝续写截断稿…');
        const res = await api(`/api/v1/sections/${sid}/continue`, {
          method: 'POST',
          body: {
            draft_text: item.content || '',
            draft_id: item.id || null,
            section_ids: secIds,
            apply: true,
          },
        });
        if (res.truncated) {
          await loadProject(S.project.id);
          toast(`续写再次截断或异常结束（${res.finish_reason || 'empty'}），原稿未动，最新进展已保留在候选稿中`, true);
          return;
        }
        if (res.partial) {
          const miss = (res.missing_headings || []).join('、');
          await loadProject(S.project.id);
          toast(`已写入部分章节，仍有章节未补全（${miss || '待核对'}），候选稿已保留`, true);
          return;
        }
        if (res.applied) {
          const first = (res.updated_sections || [])[0];
          S.selectedSecId = first?.id || sid;
          await loadProject(S.project.id);
          const cnt = (res.updated_sections || []).length || 1;
          toast(`已续写并按章节精准保存（共 ${cnt} 节）`);
        } else {
          await loadProject(S.project.id);
          toast('续写已完成，请核对候选稿后再应用');
        }
      } catch (e) { toast(e.message, true); }
    });
    $('#btnClearDrafts')?.addEventListener('click', async () => {
      if (!S.project) return;
      await api(`/api/v1/projects/${S.project.id}/drafts`, { method: 'DELETE' });
      await loadProject(S.project.id);
      toast('已清除异常稿件提示');
    });
    $('#btnApplyPendingDraft')?.addEventListener('click', async () => {
      const pend = Array.isArray((S.project?.meta || {}).pending_drafts) ? S.project.meta.pending_drafts : [];
      if (!pend.length || !S.selectedSecId || !S.project) return;
      const item = pend[pend.length - 1];
      const label = item.heading ? `「${item.heading}」` : '最近一份';
      const restHint = pend.length > 1 ? `（其余 ${pend.length - 1} 份候选稿将保留）` : '';
      if (!(await uiConfirm(`确定将${label}候选稿写入当前选中章节？${restHint}原稿会自动备份快照。`, { title: '采纳候选稿', okText: '确认写入' }))) return;
      await api(`/api/v1/sections/${S.selectedSecId}`, { method: 'PATCH', body: { content: item.content || '' } });
      const q = item.id ? `&draft_id=${encodeURIComponent(item.id)}` : '';
      await api(`/api/v1/projects/${S.project.id}/drafts?kind=pending${q}`, { method: 'DELETE' });
      await loadProject(S.project.id);
      toast(pend.length > 1 ? `已采纳候选稿（尚余 ${pend.length - 1} 份待确认）` : '已采纳候选稿');
    });

    // v2.6: Pending revisions relay, receipt banner, quick start wizard, redeem codes
    $('#btnContinueRevisions')?.addEventListener('click', () => {
      const ids = (S.project?.meta || {}).pending_revisions || [];
      if (!ids.length) return;
      startRun(['edit'], { section_ids: ids });
    });
    $('#btnReceiptExportDocx')?.addEventListener('click', () => doExport('docx'));
    $('#btnCloseReceipt')?.addEventListener('click', () => $('#runReceiptBanner')?.classList.add('hidden'));
    const syncQsWords = () => {
      if ($('#qsWords') && recommendedWordsFor) {
        $('#qsWords').value = recommendedWordsFor($('#qsDocType')?.value || '毕业初稿', '本科');
      }
    };
    $('#qsDocType')?.addEventListener('change', syncQsWords);
    $('#btnWelcomeQuick')?.addEventListener('click', () => {
      syncQsWords();
      openModal('modalQuickStart');
    });
    $('#btnQuickStartGo')?.addEventListener('click', async () => {
      const title = $('#qsTitle')?.value.trim();
      if (!title || title.length < 2) { toast('请输入至少 2 个字的题目', true); return; }
      const docType = $('#qsDocType')?.value || '毕业初稿';
      const words = Number($('#qsWords')?.value) || (recommendedWordsFor ? recommendedWordsFor(docType, '本科') : 10000);
      try {
        const proj = await api('/api/v1/projects', {
          method: 'POST',
          body: {
            title,
            doc_type: docType,
            degree: '本科',
            words,
            school_template: $('#qsTemplate')?.value || '通用',
            material: $('#qsMaterial')?.value.trim() || '',
          },
        });
        await api(`/api/v1/projects/${proj.id}/outline/default`, { method: 'POST', body: { confirm: true } });
        closeModal('modalQuickStart');
        await loadProjects();
        await loadProject(proj.id);
        toast('已极速创建项目并生成大纲骨架');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnRedeemCode')?.addEventListener('click', async () => {
      const code = ($('#redeemCodeInput')?.value || '').trim();
      if (!code) { toast('请输入兑换码', true); return; }
      try {
        const res = await api('/api/v1/me/redeem', { method: 'POST', body: { code } });
        $('#redeemCodeInput').value = '';
        toast(`兑换成功！到账 ${res.credits_added} 积分，当前余额 ${res.credit_balance}`);
        await openCreditsModal();
      } catch (e) { toast(e.message, true); }
    });
    $('#btnGenRedeemCodes')?.addEventListener('click', async () => {
      const credits = Number($('#admRedeemCredits')?.value || 0);
      const count = Number($('#admRedeemCount')?.value || 1);
      const note = ($('#admRedeemNote')?.value || '').trim();
      try {
        const res = await api('/api/v1/admin/redeem-codes', { method: 'POST', body: { credits, count, note } });
        toast(`已生成 ${res.count} 个兑换码`);
        await loadAdminRedeemCodes();
      } catch (e) { toast(e.message, true); }
    });

  return { doExport };
}
