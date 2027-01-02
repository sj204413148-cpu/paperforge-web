/* 文枢 v2.7.0 — 实时预览、引文悬浮卡、进度计时、交付前体检、导出历史与 Mode B 协议模块 */
export function createEditorToolsModule(ctx) {
  const {
    S, $, $$, esc, U, api, toast, openModal, closeModal, copyText, loadProject
  } = ctx;

  let _jobTimer = null;
  let _jobStartedAt = 0;
  let _jobTotalStages = 1;
  let _jobDoneStages = 0;
  let _jobCurStageLabel = '';

  const _STAGE_LABELS = {
    plan: '选题规划',
    literature: '真实文献',
    write: '并发写作',
    review: '审稿质检',
    edit: '统合返修',
  };

  function _fmtDuration(sec) {
    const s = Math.max(0, Math.floor(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }

  function _renderJobTimer() {
    const el = $('#consoleTimer');
    if (!el || !_jobStartedAt) return;
    const elapsed = (Date.now() - _jobStartedAt) / 1000;
    const pct = _jobTotalStages > 0 ? Math.min(99, Math.round((_jobDoneStages / _jobTotalStages) * 100)) : 0;
    let etaPart = '';
    if (_jobDoneStages > 0 && _jobDoneStages < _jobTotalStages) {
      const estRemain = (elapsed / _jobDoneStages) * (_jobTotalStages - _jobDoneStages);
      etaPart = ` · 预计剩余 ${_fmtDuration(estRemain)}`;
    }
    const stagePart = _jobCurStageLabel ? ` · ${_jobCurStageLabel}` : '';
    el.textContent = `⏱ ${_fmtDuration(elapsed)} (${_jobDoneStages}/${_jobTotalStages} · ${pct}%${stagePart}${etaPart})`;
  }

  function startJobTimer(stages = []) {
    stopJobTimer();
    _jobStartedAt = Date.now();
    _jobTotalStages = Math.max(1, Array.isArray(stages) ? stages.length : 1);
    _jobDoneStages = 0;
    _jobCurStageLabel = stages?.[0] ? (_STAGE_LABELS[stages[0]] || stages[0]) : '';
    _renderJobTimer();
    _jobTimer = setInterval(_renderJobTimer, 1000);
  }

  function updateJobProgress(stage, isDone = false) {
    if (!_jobStartedAt) startJobTimer([stage || 'write']);
    if (isDone) {
      _jobDoneStages = Math.min(_jobTotalStages, _jobDoneStages + 1);
    } else if (stage) {
      _jobCurStageLabel = _STAGE_LABELS[stage] || stage;
    }
    _renderJobTimer();
  }

  function stopJobTimer(finalNote = '') {
    if (_jobTimer) {
      clearInterval(_jobTimer);
      _jobTimer = null;
    }
    const el = $('#consoleTimer');
    if (el && _jobStartedAt) {
      const elapsed = (Date.now() - _jobStartedAt) / 1000;
      el.textContent = finalNote ? `${finalNote} · 用时 ${_fmtDuration(elapsed)}` : `已完成 · 用时 ${_fmtDuration(elapsed)}`;
    }
    _jobStartedAt = 0;
  }

  /* ================================================================ Mode B Modal */
  function refreshEditorPreview() {
    const pane = $('#sePreviewPane');
    if (!pane || !S.project) return;
    if (S.editorMode === 'edit') return;
    pane.innerHTML = U.renderPaperPreview ? U.renderPaperPreview($('#seContent').value, S.project.id) : esc($('#seContent').value);
    $$('.pv-cite', pane).forEach((btn) => {
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const rawNums = String(btn.dataset.citeNums || btn.dataset.citeIdx || '').trim();
        const nums = rawNums.split(',').map((x) => Number(x.trim())).filter((n) => n >= 1);
        const selRefs = S.references.filter((r) => r.selected);
        const pop = $('#citePopover');
        if (!pop || !nums.length) return;
        const cards = nums.map((idx) => {
          const target = selRefs[idx - 1];
          if (!target) {
            return `<div style="margin-bottom:6px"><strong>[${idx}]</strong> <span class="muted">未找到对应已选文献（可能越界）</span></div>`;
          }
          return `<div style="margin-bottom:6px"><strong>[${idx}] ${esc(target.title)}</strong><div class="muted">${esc(target.authors || '')} · ${esc(target.source || '')} (${esc(target.year || '-')})</div>${target.abstract ? `<div style="margin-top:2px;font-size:11.5px">${esc(String(target.abstract).slice(0, 140))}…</div>` : ''}</div>`;
        }).join('<hr style="border:none;border-top:1px solid rgba(148,163,184,0.2);margin:6px 0" />');
        const rect = btn.getBoundingClientRect();
        pop.innerHTML = cards;
        pop.style.left = `${Math.min(window.innerWidth - 380, Math.max(12, rect.left))}px`;
        pop.style.top = `${Math.min(window.innerHeight - 220, rect.bottom + 6)}px`;
        pop.classList.remove('hidden');
      });
    });
  }

  function renderExportPrecheck() {
    const strip = $('#exportPrecheckStrip');
    if (!strip || !S.project) return;
    const totalChars = (S.sections || []).reduce((acc, s) => {
      const txt = String(s.content || '').replace(/\s+/g, '');
      return acc + txt.length;
    }, 0);
    const targetWords = Math.max(1, Number(S.project.words) || 10000);
    const rate = Math.round((totalChars / targetWords) * 100);
    const selRefs = (S.references || []).filter((r) => r.selected);
    const q = S.quality || {};
    const stats = q.stats || {};
    const citedCount = Number(stats.cited_refs ?? (q.cited_indices ? q.cited_indices.length : 0));
    const uncitedCount = Math.max(0, selRefs.length - citedCount);
    const termIssues = Array.isArray(q.issues)
      ? q.issues.filter((i) => /术语/.test(String(i.type || ''))).length
      : 0;
    const badCites = Array.isArray(stats.out_of_range) ? stats.out_of_range.length : 0;
    const truncCount = Array.isArray(S.project.truncated_drafts)
      ? S.project.truncated_drafts.length
      : (S.project.truncated_drafts && typeof S.project.truncated_drafts === 'object' ? Object.keys(S.project.truncated_drafts).length : 0);

    const riskOk = badCites === 0 && truncCount === 0;
    strip.classList.remove('hidden');
    strip.innerHTML = `
      <div class="precheck-tile"><span class="pc-lbl">目标字数达成率</span><strong class="pc-val ${rate >= 85 ? 'ok' : (rate >= 50 ? 'warn' : '')}">${rate}%</strong><span class="pc-sub">${totalChars} / ${targetWords} 字</span></div>
      <div class="precheck-tile"><span class="pc-lbl">文献引用覆盖</span><strong class="pc-val ${uncitedCount === 0 && selRefs.length > 0 ? 'ok' : 'warn'}">${citedCount} / ${selRefs.length}</strong><span class="pc-sub">未引 ${uncitedCount} 篇</span></div>
      <div class="precheck-tile"><span class="pc-lbl">术语待统一项</span><strong class="pc-val ${termIssues === 0 ? 'ok' : 'warn'}">${termIssues} 项</strong><span class="pc-sub">${termIssues === 0 ? '跨章一致' : '可一键统一'}</span></div>
      <div class="precheck-tile"><span class="pc-lbl">残稿 / 越界引文</span><strong class="pc-val ${riskOk ? 'ok' : 'err'}">${riskOk ? '通过' : `${truncCount} 残 / ${badCites} 越`}</strong><span class="pc-sub">${riskOk ? '可放心导出' : '建议先处理'}</span></div>
    `;
  }

  function renderExportChecklistAndHistory(overrideChecklist = null) {
    renderExportPrecheck();
    const cl = overrideChecklist || S.quality?.delivery_checklist;
    const clBox = $('#deliveryChecklistBox');
    if (clBox) {
      if (cl && (cl.blocking || cl.recommended || cl.manual_checks)) {
        clBox.classList.remove('hidden');
        const li = (arr, emptyMsg) => (arr && arr.length) ? arr.map((x) => `<li>${esc(x)}</li>`).join('') : `<li class="muted">${emptyMsg}</li>`;
        clBox.innerHTML = `
          <div class="checklist-col"><h4>🚫 阻断定稿项</h4><ul>${li(cl.blocking, '无阻断问题')}</ul></div>
          <div class="checklist-col"><h4>⚠️ 建议优化项</h4><ul>${li(cl.recommended, '已全部满足')}</ul></div>
          <div class="checklist-col"><h4>✅ Word 人工核对</h4><ul>${li(cl.manual_checks, '无需额外核对')}</ul></div>
        `;
      } else {
        clBox.classList.add('hidden');
      }
    }
    const hWrap = $('#exportHistoryWrap');
    if (hWrap && S.project) {
      const hist = Array.isArray((S.project.meta || {}).export_history) ? S.project.meta.export_history : [];
      if (!hist.length) {
        hWrap.innerHTML = '';
      } else {
        hWrap.innerHTML = `<div style="font-size:12.5px;font-weight:600;margin-bottom:6px">历史导出版本（保留最近 20 版）</div>
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>版本</th><th>格式</th><th>模板</th><th>字数</th><th>导出时间</th><th>下载</th></tr></thead>
            <tbody>${hist.map((h) => `<tr>
              <td>v${h.version}${h.is_draft ? ' <span class="pill pill-warn" style="font-size:10px">草稿</span>' : ''}</td>
              <td>${esc(String(h.format || '').toUpperCase())}</td>
              <td>${esc(h.template || '-')}</td>
              <td>${h.chars || 0}</td>
              <td>${esc(U.formatTime ? U.formatTime(h.created_at) : '')}</td>
              <td><a href="${esc(h.download)}" class="btn btn-xs btn-ghost">下载</a></td>
            </tr>`).join('')}</tbody>
          </table></div>`;
      }
    }
  }

  async function openModeB(stage, modeOverride = null) {
    if (!S.project) return;
    S.modeBStage = stage;
    const mode = modeOverride || $('#modeBPromptMode')?.value || 'agent';
    if ($('#modeBPromptMode')) $('#modeBPromptMode').value = mode;
    const gs = Number($('#wGroupSize')?.value || 2);
    try {
      const data = await api(`/api/v1/projects/${S.project.id}/stages/${stage}/prompt?group_size=${gs}&mode=${mode}`);
      $('#modeBTitle').textContent = `外部 Agent 协议 (Mode B) · ${data.role || stage}`;
      $('#modeBInput').value = '';
      const box = $('#modeBPrompts');

      if (stage === 'write') {
        $('#modeBHint').textContent = '把每个分片 task.prompt 分别交给独立对话的 Agent 并行写作；回收时可直接粘贴单段 Markdown、多段用 ===TASK=== 分隔，或粘贴 JSON {"results": [...]}。';
        $('#modeBSubmitLabel').textContent = '粘贴分片 Markdown 或 {"results": [...]}';
        const tasks = data.tasks || [];
        box.innerHTML = tasks.map((t, i) => `
          <div class="prompt-card">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <strong>${esc(t.task_id)} · ${(t.sections || []).map((s) => esc(s.heading)).join(' / ')}（约 ${t.word_budget} 字）</strong>
              <button class="btn btn-xs btn-ghost" data-cp-task="${i}">复制 System + Prompt</button>
            </div>
            <pre>${esc(t.prompt)}</pre>
          </div>
        `).join('') || '<div class="empty-hint">暂无写作分片</div>';
        $$('[data-cp-task]', box).forEach((btn) => {
          btn.addEventListener('click', () => {
            const t = tasks[Number(btn.dataset.cpTask)];
            copyText(`【SYSTEM】\n${t.system}\n\n【USER】\n${t.prompt}`, `已复制 ${t.task_id}`);
          });
        });
      } else {
        $('#modeBHint').textContent = `将下方 Prompt 交给外部 Agent 执行，然后把其返回的 JSON 粘贴到输入框提交至 ${data.submit_endpoint}。`;
        $('#modeBSubmitLabel').textContent = '粘贴外部 Agent 返回的 JSON 对象';
        box.innerHTML = `
          <div class="prompt-card">
            <div style="display:flex;justify-content:space-between;align-items:center">
              <strong>${esc(data.role || stage)} Prompt</strong>
              <button class="btn btn-xs btn-ghost" id="btnCopySinglePrompt">复制 System + Prompt</button>
            </div>
            <pre>${esc(data.prompt || '')}</pre>
          </div>
        `;
        $('#btnCopySinglePrompt')?.addEventListener('click', () => {
          copyText(`【SYSTEM】\n${data.system || ''}\n\n【USER】\n${data.prompt || ''}`, '已复制提示词');
        });
      }
      openModal('modalModeB');
    } catch (e) { toast(e.message, true); }
  }

  async function submitModeB() {
    if (!S.project || !S.modeBStage) return;
    const raw = $('#modeBInput').value.trim();
    if (!raw) { toast('请先粘贴外部 Agent 返回的内容', true); return; }
    try {
      let body;
      if (S.modeBStage === 'write') {
        if (raw.startsWith('{')) {
          body = JSON.parse(raw);
        } else {
          body = { results: raw.split(/\n?===TASK===\n?/).map((x) => x.trim()).filter(Boolean) };
        }
      } else {
        const cleaned = raw.replace(/^```(?:json)?\s*|\s*```$/g, '').trim();
        body = JSON.parse(cleaned);
      }
      const res = await api(`/api/v1/projects/${S.project.id}/stages/${S.modeBStage}/submit`, {
        method: 'POST', body,
      });
      if (S.modeBStage === 'write' && res && res.filled === 0) {
        const unk = (res.unknown_headings || []).join('、');
        const rej = (res.rejected_headings || []).join('、');
        const amb = (res.ambiguous_headings || []).join('、');
        toast(`未写入任何章节！未匹配：${unk || '无'}；被拦截：${rej || '无'}；同名歧义：${amb || '无'}`, true);
        return;
      }
      closeModal('modalModeB');
      await loadProject(S.project.id);
      toast(`已提交 ${S.modeBStage} 阶段结果`);
    } catch (e) { toast(`提交失败：${e.message}`, true); }
  }



  return {
    refreshEditorPreview, renderExportChecklistAndHistory, openModeB, submitModeB,
    startJobTimer, updateJobProgress, stopJobTimer,
  };
}
