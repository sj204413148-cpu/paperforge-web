/* 文枢 v2.7.0 — 零构建原生 ES Module 主工作台入口 */
import { createOnboardingModule } from './modules/onboarding.js?v=2.7.0';
import { createLiteratureModule } from './modules/literature.js?v=2.7.0';
import { createAccountAdminModule } from './modules/account_admin.js?v=2.7.0';
import { createEditorToolsModule } from './modules/editor_tools.js?v=2.7.0';
import { bindEditorAndExportEvents } from './modules/bindings_editor.js?v=2.7.0';
import { createDialogModule } from './modules/dialog.js?v=2.7.0';
import { createLandingModule } from './modules/landing.js?v=2.7.0';

  'use strict';

  const U = window.WenshuUtils || {};
  const ONBOARD_DONE_KEY = 'wenshu_onboard_done';
  const GUIDE_HIDE_KEY = 'wenshu_guide_strip_hidden';

  function safeGetStorage(key) {
    if (U.safeGetStorage) return U.safeGetStorage(key);
    try { return localStorage.getItem(key); } catch { return null; }
  }
  function safeSetStorage(key, val) {
    if (U.safeSetStorage) { U.safeSetStorage(key, val); return; }
    try { localStorage.setItem(key, val); } catch {}
  }
  function safeRemoveStorage(key) {
    if (U.safeRemoveStorage) { U.safeRemoveStorage(key); return; }
    try { localStorage.removeItem(key); } catch {}
  }

  const S = {
    meta: null,
    user: null,
    llmConfig: null,
    config: null,
    projects: [],
    projTotal: 0,
    projQuery: '',
    projOffset: 0,
    projPageSize: 30,
    llmVerifiedSig: '',
    autoExportedJobId: '',
    editorMode: 'edit',
    polishCtx: null,
    project: null,
    sections: [],
    references: [],
    uploads: [],
    manifest: null,
    job: null,
    quality: null,
    activities: [],
    outlineDraft: [],
    activeTab: 'plan',
    selectedSecId: null,
    searchResults: [],
    searchSources: {},
    es: null,
    sseKeepaliveTimer: null,
    lastSeq: -1,
    sseRetry: 0,
    sseRetryTimer: null,
    sseFinished: false,
    modeBStage: null,
    consoleOpen: true,
    codeTimer: null,
    resetCodeTimer: null,
    onboardStep: 0,
    guideAction: null,
    demoCreating: false,
    editingRefId: null,
    secDirty: false,
    secEditSeq: 0,
    outlineDirty: false,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  function countChars(text) {
    return String(text || '').replace(/\s+/g, '').length;
  }

  function toast(msg, isErr = false) {
    const el = $('#toast');
    el.textContent = msg;
    el.className = 'toast show' + (isErr ? ' err' : '');
    clearTimeout(el._t);
    el._t = setTimeout(() => { el.className = 'toast'; }, 3000);
  }

  let _refreshInflight = null;
  function refreshSession() {
    if (!isWeb()) return Promise.resolve(true);
    if (_refreshInflight) return _refreshInflight;
    _refreshInflight = fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'same-origin' })
      .then((r) => r.ok)
      .catch(() => false)
      .finally(() => { _refreshInflight = null; });
    return _refreshInflight;
  }

  async function api(path, { method = 'GET', body, formData, _retried = false } = {}) {
    const opts = { method, headers: { 'X-Requested-With': 'PaperForge-Web' }, credentials: 'same-origin' };
    if (formData) {
      opts.body = formData;
    } else if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    if (resp.status === 401 && S.meta?.auth_required && !_retried && !path.startsWith('/api/v1/auth/')) {
      const okRefresh = await refreshSession();
      if (okRefresh) {
        return api(path, { method, body, formData, _retried: true });
      }
      showAuthView();
    }
    const json = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = typeof json.detail === 'string'
        ? json.detail
        : (Array.isArray(json.detail) ? json.detail.map((d) => d.msg).join('；') : `请求失败 (${resp.status})`);
      if (resp.status === 402) {
        toast(`${detail}（点击右上角「模型设置」可切换自有 Key）`, true);
      }
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return json.data !== undefined ? json.data : json;
  }

  const {
    uiConfirm, uiPrompt, uiChoice, cancel: cancelDialog, bind: bindDialogEvents, onModalOpened, onModalClosed,
  } = createDialogModule({ $, $$, S, closeOnboarding: (v) => closeOnboarding(v) });

  function openModal(id) {
    const el = $('#' + id);
    if (!el) return;
    el.classList.remove('hidden');
    if (id !== 'modalDialog') onModalOpened(el);
  }
  function closeModal(id) {
    if (id === 'modalDialog') { cancelDialog(); return; }
    const el = $('#' + id);
    if (!el || el.classList.contains('hidden')) return;
    el.classList.add('hidden');
    onModalClosed(el);
  }

  function fillSelect(el, items, selectedVal) {
    el.innerHTML = items.map((it) => {
      const val = typeof it === 'string' ? it : it.value;
      const lbl = typeof it === 'string' ? it : it.label;
      return `<option value="${esc(val)}">${esc(lbl)}</option>`;
    }).join('');
    if (selectedVal !== undefined && selectedVal !== null) el.value = selectedVal;
  }

  function safeUrl(url) {
    const s = String(url || '').trim();
    return /^https?:\/\//i.test(s) ? s : '';
  }

  async function copyText(text, label = '已复制') {
    try {
      await navigator.clipboard.writeText(text);
      toast(label);
    } catch {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      toast(label);
    }
  }

  /* ================================================================ Boot & Auth */
  function isWeb() { return !!S.meta?.auth_required; }

  function setMobileSidebar(open) {
    const layout = $('#appLayout');
    const btn = $('#btnMobileSidebar');
    const backdrop = $('#sidebarBackdrop');
    if (!layout) return;
    layout.classList.toggle('sidebar-open', !!open);
    if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (backdrop) backdrop.classList.toggle('hidden', !open);
  }

  function clearSensitiveInputs() {
    ['#loginPassword', '#regPassword', '#regCode', '#resetPassword', '#resetCode',
      '#chgOldPwd', '#chgNewPwd', '#cfgApiKey', '#cfgS2Key', '#admPlatKey'].forEach((sel) => {
      const el = $(sel);
      if (el) el.value = '';
    });
    $$('input[data-stage-key], input[data-adm-stage-key]').forEach((el) => { el.value = ''; });
  }

  function collectEditorDraft() {
    return {
      content: $('#seContent')?.value ?? '',
      heading: $('#seHeading')?.value ?? '',
      target_words: Number($('#seTargetWords')?.value) || 600,
      intent: $('#seIntent')?.value ?? '',
    };
  }

  function flushCurrentSectionDraft() {
    if (!S.selectedSecId) return;
    const curSec = S.sections.find((s) => s.id === S.selectedSecId);
    if (!curSec) return;
    const base = {
      content: curSec.content || '',
      heading: curSec.heading || '',
      target_words: Number(curSec.target_words) || 600,
      intent: curSec.intent || '',
    };
    const cur = collectEditorDraft();
    const changed = cur.content !== base.content || cur.heading !== base.heading
      || cur.target_words !== base.target_words || cur.intent !== base.intent;
    if (changed) U.saveDraft?.(S.selectedSecId, cur, base);
  }

  function showAuthView(previewOnly = false) {
    setMobileSidebar(false);
    $('#btnMobileSidebar')?.classList.add('hidden');
    if (!previewOnly) {
      closeStream();
      clearSensitiveInputs();
      S.user = null;
      S.project = null;
    }
    const canEnterDirect = previewOnly || !isWeb() || !!S.user;
    $('#authView').classList.remove('hidden');
    $('#appLayout').classList.add('hidden');
    $('#authLocalNotice')?.classList.toggle('hidden', !canEnterDirect);
    $('#btnOpenLanding')?.classList.add('hidden');
    $('#btnOpenGuide')?.classList.add('hidden');
    closeModal('modalOnboarding');
    if (!previewOnly) {
      $('#creditBadge').classList.add('hidden');
      $('#btnOpenTokens').classList.add('hidden');
      $('#btnOpenAdmin').classList.add('hidden');
      $('#btnLogout').classList.add('hidden');
      $('#btnOpenTemplates').classList.add('hidden');
      $('#btnOpenSettings').classList.add('hidden');
      $('#llmBadge').classList.add('hidden');
    }
    $('#authTabRegister').classList.toggle('hidden', isWeb() && S.meta?.allow_signup === false);
    $('#regCodeRow').classList.toggle('hidden', !isWeb() || S.meta?.require_email_verification === false);
    syncLandingState(previewOnly);
    window.scrollTo({ top: 0 });
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  function showAppShell() {
    $('#authView').classList.add('hidden');
    $('#appLayout').classList.remove('hidden');
    $('#btnMobileSidebar')?.classList.remove('hidden');
    $('#btnOpenLanding')?.classList.remove('hidden');
    $('#btnOpenGuide')?.classList.remove('hidden');
    $('#btnOpenTemplates').classList.remove('hidden');
    $('#btnOpenSettings').classList.remove('hidden');
    $('#llmBadge').classList.remove('hidden');
    if (isWeb()) {
      $('#creditBadge').classList.remove('hidden');
      $('#btnOpenTokens').classList.remove('hidden');
      $('#btnLogout').classList.remove('hidden');
      $('#btnOpenAdmin').classList.toggle('hidden', S.user?.role !== 'admin');
    }
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  async function refreshMe() {
    if (!isWeb()) return;
    const me = await api('/api/v1/me');
    S.user = me.user;
    S.llmConfig = me.llm;
    $('#creditBadge').textContent = `💰 ${S.user.credit_balance ?? 0} 积分`;
    $('#btnOpenAdmin').classList.toggle('hidden', S.user.role !== 'admin');
    if (!$('#modalOnboarding')?.classList.contains('hidden')) renderOnboardingLiveStatus();
  }

  async function bootWorkspace() {
    showAppShell();
    await loadMeta();
    await Promise.all([loadConfig(), loadProjects(), isWeb() ? refreshMe() : Promise.resolve()]);
    if (S.projects.length > 0) {
      await loadProject(S.projects[0].id);
    } else {
      showWelcome();
    }
    maybeAutoOpenOnboarding();
  }

  let _eventsBound = false;
  async function init() {
    if (!_eventsBound) { bindEvents(); _eventsBound = true; }
    try {
      hideBootError();
      await loadMeta();
      if (isWeb()) {
        if (S.meta?.authenticated === false) { showAuthView(); return; }
        try { await refreshMe(); } catch { showAuthView(); return; }
      }
      await bootWorkspace();
    } catch (err) {
      showBootError(err, () => init());
    }
  }

  async function loadMeta() {
    S.meta = await api('/api/v1/meta');
    const docTypes = Object.keys(S.meta.doc_types || {});
    const degrees = Object.keys(S.meta.degree_profiles || {});
    const tplNames = (S.meta.templates || []).map((t) => t.name);
    fillSelect($('#pDocType'), docTypes);
    fillSelect($('#newDocType'), docTypes);
    fillSelect($('#pDegree'), degrees);
    fillSelect($('#newDegree'), degrees, '本科');
    fillSelect($('#pTemplate'), tplNames);
    fillSelect($('#newTemplate'), tplNames);
    fillSelect($('#expTemplate'), tplNames);
    if ($('#qsDocType')) fillSelect($('#qsDocType'), docTypes);
    if ($('#qsTemplate')) fillSelect($('#qsTemplate'), tplNames);
  }

  function getLlmConfigSig(cfg) {
    if (!cfg) return '';
    const mode = cfg.effective_mode || (isWeb() ? (cfg.use_byok ? 'byok' : 'platform') : 'local');
    const rawUrl = mode === 'platform' ? '' : String(cfg.llm_base_url || cfg.base_url || '').trim().replace(/\/+$/, '');
    const model = String(cfg.llm_model || cfg.platform_model || 'deepseek-chat').trim();
    const fmt = String(cfg.llm_api_format || cfg.api_format || 'auto').trim().toLowerCase() || 'auto';
    const hasKey = (cfg.has_api_key !== undefined ? !!cfg.has_api_key : !!cfg.llm_ready) ? '1' : '0';
    return `${mode}|${rawUrl}|${model}|${fmt}|${hasKey}`;
  }

  function recommendedWordsFor(docType, degree) {
    const fixed = {
      '设计方案报告': 1500,
      '文献综述': 2000,
      '开题报告': 2000,
      '任务书': 1000,
    };
    if (fixed[docType]) return fixed[docType];
    return S.meta?.degree_profiles?.[degree]?.words || 10000;
  }

  async function loadConfig() {
    S.config = await api('/api/v1/config');
    const badge = $('#llmBadge');
    if (S.config.llm_ready) {
      const isPlatformUser = isWeb() && S.config.effective_mode === 'platform' && S.user?.role !== 'admin';
      if (isPlatformUser) {
        badge.className = 'badge ok topbar-badge';
        badge.textContent = `平台引擎 · ${S.config.llm_model || '文枢智能引擎'}`;
      } else {
        const curSig = getLlmConfigSig(S.config);
        const isOk = !!(S.llmVerifiedSig && S.llmVerifiedSig === curSig);
        badge.className = isOk ? 'badge ok topbar-badge' : 'badge warn topbar-badge';
        const modeLbl = S.config.effective_mode === 'byok'
          ? 'BYOK'
          : (isWeb() ? '平台模型' : '内置智能体');
        const stateLbl = isOk ? '已连通' : '已填写/未测';
        badge.textContent = `${modeLbl} · ${stateLbl} · ${S.config.llm_model}`;
      }
    } else {
      S.llmVerifiedSig = '';
      badge.className = 'badge warn topbar-badge';
      badge.textContent = isWeb() ? '请配置 BYOK API Key' : '外部协作模式（未配置 API Key）';
    }
    if (!$('#modalOnboarding')?.classList.contains('hidden')) renderOnboardingLiveStatus();
  }

  async function loadProjects({ append = false } = {}) {
    const q = S.projQuery || '';
    const offset = append ? S.projects.length : 0;
    const params = new URLSearchParams({
      paginated: 'true',
      limit: String(S.projPageSize),
      offset: String(offset),
    });
    if (q) params.set('q', q);
    const data = await api(`/api/v1/projects?${params.toString()}`);
    if (Array.isArray(data)) {
      S.projects = data;
      S.projTotal = data.length;
    } else {
      S.projects = append ? S.projects.concat(data.items || []) : (data.items || []);
      S.projTotal = Number(data.total || S.projects.length);
    }
    S.projOffset = S.projects.length;
    renderProjectList();
  }

  function showWelcome() {
    closeStream();
    S.project = null;
    $('#runReceiptBanner')?.classList.add('hidden');
    $('#consoleWrap')?.classList.add('hidden');
    $('#welcomeView').classList.remove('hidden');
    $('#workspaceView').classList.add('hidden');
    $('#projectSummary').classList.add('hidden');
    renderProjectList();
  }

  async function loadProject(pid) {
    try {
      if (S.secDirty && S.selectedSecId) flushCurrentSectionDraft();
      closeStream();
      $('#runReceiptBanner')?.classList.add('hidden');
      $('#consoleWrap')?.classList.add('hidden');
      if ($('#consoleBody')) $('#consoleBody').innerHTML = '';
      S.quality = null;
      S.activities = [];
      S.searchSources = {};
      if ($('#exportResult')) $('#exportResult').textContent = '';
      if ($('#deliveryChecklistBox')) {
        $('#deliveryChecklistBox').innerHTML = '';
        $('#deliveryChecklistBox').classList.add('hidden');
      }
      const data = await api(`/api/v1/projects/${pid}`);
      S.project = data.project;
      S.sections = data.sections || [];
      S.references = data.references || [];
      S.uploads = data.uploads || [];
      S.manifest = data.manifest;
      S.job = data.job;
      S.searchResults = [];
      S.secDirty = false;
      S.outlineDirty = false;
      if ($('#sQuery')) $('#sQuery').value = S.project.title || '';
      if ($('#searchResults')) $('#searchResults').innerHTML = '';
      S.outlineDraft = S.sections.map((s) => ({
        id: s.id, level: s.level, heading: s.heading, target_words: s.target_words, intent: s.intent || '',
      }));
      if (!S.selectedSecId || !S.sections.some((s) => s.id === S.selectedSecId)) {
        S.selectedSecId = S.sections[0]?.id || null;
      }
      $('#welcomeView').classList.add('hidden');
      $('#workspaceView').classList.remove('hidden');
      setMobileSidebar(false);
      renderAll();

      if (S.job && (S.job.status === 'running' || S.job.status === 'queued')) {
        attachJobStream(pid, S.job.job_id || S.job.id, -1);
      }
      if (S.activeTab === 'review') await loadQuality();
      if (S.activeTab === 'export') await loadActivities();
    } catch (e) {
      toast(e.message, true);
    }
  }

  function renderAll() {
    renderProjectList();
    renderSummary();
    renderGuideStrip();
    renderPipelineBar();
    renderPlanTab();
    renderLiteratureTab();
    renderWriteTab();
    renderReviewTab();
    renderExportTab();
  }


  /* ================================================================ Sidebar */
  function renderProjectList() {
    const box = $('#projectList');
    if (!S.projects.length) {
      box.innerHTML = `<div class="empty-hint">${S.projQuery ? '未找到匹配项目' : '暂无项目，点击上方新建'}</div>`;
      $('#btnLoadMoreProj')?.classList.add('hidden');
      return;
    }
    $('#btnLoadMoreProj')?.classList.toggle('hidden', S.projects.length >= S.projTotal);
    box.innerHTML = S.projects.map((p) => {
      const active = S.project && S.project.id === p.id ? ' active' : '';
      const curAttr = active ? ' aria-current="true"' : '';
      return `<div class="proj-item${active}" data-pid="${esc(p.id)}">
        <button type="button" class="proj-open-btn" data-open-pid="${esc(p.id)}"${curAttr} aria-label="打开项目：${esc(p.title)}">
          <span class="proj-item-title">${esc(p.title)}</span>
          <span class="proj-item-meta">${esc(p.doc_type)} · ${esc(p.degree)} · ${esc(p.words)} 字</span>
        </button>
        <button type="button" class="proj-del" data-del="${esc(p.id)}" title="删除项目" aria-label="删除项目：${esc(p.title)}">✕</button>
      </div>`;
    }).join('');
    $$('.proj-open-btn', box).forEach((btn) => {
      btn.addEventListener('click', () => loadProject(btn.dataset.openPid));
    });
    $$('.proj-del', box).forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const pid = btn.dataset.del;
        if (!(await uiConfirm('确认删除该项目及其全部文献、章节和日志？', { title: '删除项目确认', okText: '确认删除' }))) return;
        try {
          await api(`/api/v1/projects/${pid}`, { method: 'DELETE' });
          await loadProjects();
          if (S.project && S.project.id === pid) {
            closeStream();
            if (S.projects.length) await loadProject(S.projects[0].id);
            else showWelcome();
          }
          toast('项目已删除');
        } catch (err) { toast(err.message, true); }
      });
    });
  }

  function renderSummary() {
    const card = $('#projectSummary');
    if (!S.manifest) { card.classList.add('hidden'); return; }
    card.classList.remove('hidden');
    const st = S.manifest.stats || {};
    const us = S.manifest.usage || {};
    card.innerHTML = `
      <div class="summary-row"><span class="muted">字数进度</span><strong>${st.chars || 0} / ${st.target || 0}</strong></div>
      <div class="summary-row"><span class="muted">章节完成</span><strong>${st.written || 0} / ${st.sections || 0}</strong></div>
      <div class="summary-row"><span class="muted">已选文献</span><strong>${st.refs || 0} 篇</strong></div>
      <div class="summary-row"><span class="muted">累计 Token</span><strong>${us.total_tokens || 0}</strong></div>
    `;
  }

  /* ================================================================ Pipeline & SSE */
  function renderPipelineBar() {
    if (!S.manifest) return;
    const isRunning = S.job && (S.job.status === 'running' || S.job.status === 'queued');
    const statusMap = {
      done: '已完成', ready: '就绪', blocked: '待前置', partial: '部分完成', stale: '待复检',
    };
    $('#pipelineStages').innerHTML = (S.manifest.stages || []).map((st) => {
      const cls = st.status === 'done' ? 'done' : (st.status === 'blocked' ? 'blocked' : (st.status === 'stale' ? 'warn' : ''));
      const label = statusMap[st.status] || st.status;
      return `<div class="stage-card ${cls}" data-jump="${esc(st.key)}" title="${esc(st.duty || '')}">
        <div class="stage-top"><span>${esc(st.emoji || '')}</span><span>${esc(st.role)}</span></div>
        <div class="stage-st">${esc(label)}</div>
      </div>`;
    }).join('');
    $$('.stage-card', $('#pipelineStages')).forEach((el) => {
      el.addEventListener('click', () => switchTab(el.dataset.jump));
    });
    $('#btnRunAll').disabled = isRunning;
    $('#btnCancelJob').classList.toggle('hidden', !isRunning);
    syncLandingState(true);
  }

  function closeStream() {
    if (S.sseKeepaliveTimer) { clearInterval(S.sseKeepaliveTimer); S.sseKeepaliveTimer = null; }
    clearTimeout(S.sseRetryTimer);
    S.sseRetryTimer = null;
    if (S.es) { S.es.close(); S.es = null; }
  }

  function appendConsole(tag, tagCls, text, promptText = '') {
    $('#consoleWrap').classList.remove('hidden');
    const body = $('#consoleBody');
    const row = document.createElement('div');
    row.className = 'log-row';
    const promptHtml = promptText
      ? `<details class="log-prompt"><summary>查看该智能体收到的动态 Prompt</summary><pre>${esc(promptText)}</pre></details>`
      : '';
    row.innerHTML = `<span class="log-tag ${esc(tagCls)}">${esc(tag)}</span><span>${esc(text)}</span>${promptHtml}`;
    body.appendChild(row);
    body.scrollTop = body.scrollHeight;
  }

  async function startRun(stages, options = {}) {
    if (!S.project) return;
    try {
      $('#consoleBody').innerHTML = '';
      $('#consoleWrap').classList.remove('hidden');
      $('#consoleBody').classList.remove('hidden');
      $('#consoleDot').className = 'dot running';
      $('#consoleStatus').textContent = '运行中…';
      S.job = await api(`/api/v1/projects/${S.project.id}/run`, {
        method: 'POST', body: { stages, options },
      });
      S.lastSeq = -1;
      renderPipelineBar();
      attachJobStream(S.project.id, S.job.job_id || S.job.id, -1);
    } catch (e) {
      $('#consoleDot').className = 'dot error';
      $('#consoleStatus').textContent = e.message;
      toast(e.message, true);
    }
  }

  async function handleJobTerminalState(pid, jobInfo, fromReconnect = false) {
    S.sseFinished = true;
    closeStream();
    const status = String(jobInfo?.status || 'done');
    const isPartial = !!jobInfo?.partial;
    const jid = String(jobInfo?.job_id || jobInfo?.id || '');
    const msg = String(jobInfo?.summary_message || jobInfo?.message || jobInfo?.error || '');
    const dot = $('#consoleDot');
    const cStatus = $('#consoleStatus');

    if (status === 'cancelled') {
      if (dot) dot.className = 'dot';
      if (cStatus) cStatus.textContent = '任务已取消';
      appendConsole('CANCEL', '', fromReconnect ? '断线期间任务已取消' : '任务已由用户取消');
      if (S.project && S.project.id === pid) await loadProject(pid);
      if (isWeb()) await refreshMe().catch(() => {});
      return;
    }
    if (status === 'error') {
      if (dot) dot.className = 'dot error';
      if (cStatus) cStatus.textContent = '任务异常结束';
      appendConsole('ERROR', 'error', msg || '执行失败');
      if (S.project && S.project.id === pid) await loadProject(pid);
      if (isWeb()) await refreshMe().catch(() => {});
      toast(msg || '任务执行失败', true);
      return;
    }

    if (dot) dot.className = isPartial ? 'dot running' : 'dot done';
    if (cStatus) cStatus.textContent = isPartial ? '部分完成（存在失败分片或截断）' : '任务全部完成';
    stopJobTimer(isPartial ? '部分完成' : '已完成');
    appendConsole(
      isPartial ? 'PARTIAL' : 'DONE',
      isPartial ? 'error' : 'done',
      msg || (isPartial
        ? '流水线部分完成，请检查上方失败或截断条目'
        : (fromReconnect ? '断线期间任务已完成' : '流水线执行完成')),
    );
    if (S.project && S.project.id === pid) await loadProject(pid);
    if (isWeb()) await refreshMe().catch(() => {});
    if (!S.project || S.project.id !== pid) return;
    const receipt = $('#runReceiptBanner');
    if (receipt) {
      const used = Number(jobInfo?.credits_used || 0);
      const creditPart = (isWeb() && used > 0)
        ? ` · 本次消耗 ${used} 积分（剩余 ${jobInfo?.balance_after ?? S.user?.credit_balance ?? 0} 积分）`
        : '';
      $('#runReceiptText').textContent = `${isPartial ? '⚠️ 任务部分完成（有章节失败或被截断，已保留原稿）' : '✅ 流水线执行完成'}${creditPart}`;
      receipt.classList.remove('hidden');
    }
    if (!isPartial && $('#optAutoExport')?.checked && S.project && S.project.id === pid && (!jid || S.autoExportedJobId !== jid)) {
      if (jid) S.autoExportedJobId = jid;
      await doExport('docx');
    } else {
      toast(isPartial ? '任务部分完成，请查看日志或恢复截断残稿' : '多智能体任务完成', isPartial);
    }
  }

  function attachJobStream(pid, jobId = '', afterSeq = -1, isReconnect = false) {
    closeStream();
    if (!isReconnect) {
      S.sseRetry = 0;
      S.sseFinished = false;
    }
    $('#consoleWrap').classList.remove('hidden');
    $('#consoleDot').className = 'dot running';
    $('#consoleStatus').textContent = isReconnect ? `重连实时事件流（第 ${S.sseRetry} 次）…` : '已连接实时事件流…';
    const qs = new URLSearchParams({ after: String(afterSeq) });
    if (jobId) qs.set('job_id', jobId);
    const es = new EventSource(`/api/v1/projects/${pid}/run/events?${qs.toString()}`);
    S.es = es;
    if (isWeb() && !S.sseKeepaliveTimer) {
      S.sseKeepaliveTimer = setInterval(() => { refreshSession(); }, 20 * 60 * 1000);
    }

    const parse = (e) => {
      try {
        const obj = JSON.parse(e.data || '{}');
        if (typeof obj.seq === 'number' && obj.seq > S.lastSeq) S.lastSeq = obj.seq;
        S.sseRetry = 0;
        return obj;
      } catch { return {}; }
    };

    es.addEventListener('quota_exceeded', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      appendConsole('QUOTA', 'error', d.message || '平台积分已耗尽');
      if (isWeb()) refreshMe().catch(() => {});
    });

    es.addEventListener('job_start', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      startJobTimer(d.stages || []);
      appendConsole('JOB', 'start', `启动阶段：${(d.stages || []).join(' → ')}`);
    });
    es.addEventListener('stage_start', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      updateJobProgress(d.stage, false);
      appendConsole(d.stage || 'STAGE', 'start', `进入「${d.role || d.stage}」阶段`);
    });
    es.addEventListener('stage_skip', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      appendConsole(d.stage || 'SKIP', '', `跳过：${d.message || ''}`);
    });
    es.addEventListener('write_plan', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      appendConsole('WRITE', 'start', `并发拆分为 ${d.count || 0} 个独立上下文分片任务`);
    });
    es.addEventListener('agent', (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      const cls = d.status === 'done' ? 'done' : (d.status === 'error' ? 'error' : 'start');
      appendConsole(d.agent || d.role || d.stage, cls, d.message || d.status, d.prompt || '');
    });
    es.addEventListener('stage_done', async (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      updateJobProgress(d.stage, true);
      appendConsole(d.stage || 'STAGE', 'done', `阶段完成（${d.seconds ?? 0}s）`);
      if (S.project && S.project.id === pid) await refreshSilent(pid);
    });
    es.addEventListener('job_done', async (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      await handleJobTerminalState(pid, { ...d, id: d.job_id || jobId, status: 'done' }, false);
    });
    es.addEventListener('job_cancelled', async () => {
      if (!S.project || S.project.id !== pid) return;
      await handleJobTerminalState(pid, { id: jobId, status: 'cancelled' }, false);
    });
    es.addEventListener('job_error', async (e) => {
      if (!S.project || S.project.id !== pid) return;
      const d = parse(e);
      await handleJobTerminalState(pid, { ...d, id: d.job_id || jobId, status: 'error' }, false);
    });
    es.addEventListener('end', () => { S.sseFinished = true; closeStream(); });
    es.onerror = () => {
      if (!S.es) return;
      es.close();
      S.es = null;
      if (S.sseFinished || !S.project || S.project.id !== pid) return;
      if (S.sseRetry >= 6) {
        $('#consoleStatus').textContent = '实时流多次重连失败，可刷新页面续看进度';
        return;
      }
      S.sseRetry += 1;
      const delayMs = Math.min(10000, 1000 * Math.pow(1.6, S.sseRetry - 1));
      $('#consoleStatus').textContent = `连接波动，${Math.round(delayMs / 1000)}s 后自动续连…`;
      S.sseRetryTimer = setTimeout(async () => {
        if (S.sseFinished || !S.project || S.project.id !== pid) return;
        if (isWeb()) {
          const refreshed = await refreshSession();
          if (!refreshed) {
            showAuthView();
            toast('登录已过期，请重新登录后查看任务进度', true);
            return;
          }
        }
        try {
          const st = await api(`/api/v1/projects/${pid}`);
          const job = st.job;
          if (!job || !['queued', 'running'].includes(job.status)) {
            if (!S.project || S.project.id !== pid) return;
            await handleJobTerminalState(pid, job || { id: jobId, status: 'done' }, true);
            return;
          }
          attachJobStream(pid, job.job_id || job.id || jobId, S.lastSeq, true);
        } catch {
          attachJobStream(pid, jobId, S.lastSeq, true);
        }
      }, delayMs);
    };
  }

  async function refreshSilent(pid) {
    try {
      const data = await api(`/api/v1/projects/${pid}`);
      S.project = data.project;
      S.sections = data.sections || [];
      S.references = data.references || [];
      S.uploads = data.uploads || [];
      S.manifest = data.manifest;
      S.job = data.job;
      S.outlineDraft = S.sections.map((s) => ({
        id: s.id, level: s.level, heading: s.heading, target_words: s.target_words, intent: s.intent || '',
      }));
      if (!S.selectedSecId && S.sections.length) S.selectedSecId = S.sections[0].id;
      renderAll();
    } catch { /* ignore */ }
  }

  /* ================================================================ Tabs */
  function switchTab(tab) {
    // Pipeline stage key 'edit' maps to tab 'export'
    const mapped = tab === 'edit' ? 'export' : tab;
    S.activeTab = mapped;
    $$('.tab', $('#mainTabs')).forEach((b) => b.classList.toggle('active', b.dataset.tab === mapped));
    $$('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + mapped));
    if (mapped === 'review' && S.project) loadQuality();
    if (mapped === 'export' && S.project) loadActivities();
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  /* ================================================================ Tab 1: Plan */
  function renderDocFields(docType, values = {}) {
    const prof = (S.meta?.doc_profiles || {})[docType];
    const box = $('#pDocFields');
    if (!prof || !prof.fields || !prof.fields.length) { box.innerHTML = ''; return; }
    box.innerHTML = prof.fields.map((f) => {
      const val = values[f.key] || '';
      const span = f.multiline ? ' span-2' : '';
      const ctrl = f.multiline
        ? `<textarea data-df="${esc(f.key)}" rows="2" placeholder="${esc(f.placeholder || '')}">${esc(val)}</textarea>`
        : `<input data-df="${esc(f.key)}" type="text" value="${esc(val)}" placeholder="${esc(f.placeholder || '')}" />`;
      return `<div class="field${span}"><label>${esc(f.label)}</label>${ctrl}</div>`;
    }).join('');
  }

  function collectDocFields() {
    const out = {};
    $$('[data-df]', $('#pDocFields')).forEach((el) => { out[el.dataset.df] = el.value; });
    return out;
  }

  function syncOutlineBanners() {
    if (!S.project) return;
    const meta = S.project.meta || {};
    const backups = Array.isArray(meta.outline_backups) ? meta.outline_backups : [];
    const hasBackup = backups.length > 0 || !!((meta.outline_backup || {}).sections || []).length;
    const rb = $('#btnRestoreOutline');
    if (rb) {
      rb.classList.toggle('hidden', !hasBackup);
      const count = backups.length || (hasBackup ? 1 : 0);
      rb.textContent = count > 1 ? `↩ 撤销上次大纲替换（剩 ${count} 版）` : '↩ 撤销上次大纲替换';
    }
    const orphans = Array.isArray(meta.orphaned_sections) ? meta.orphaned_sections : [];
    const oBanner = $('#orphanedBanner');
    if (oBanner) {
      oBanner.classList.toggle('hidden', !orphans.length);
      if (orphans.length) {
        $('#orphanedText').textContent = `重新规划或删节后有 ${orphans.length} 个含正文的旧章节未被匹配（${orphans.map((x) => x.heading).join('、')}），已安全保留，不会丢失。`;
      }
    }
  }

  function renderPlanTab() {
    if (!S.project) return;
    $('#pTitle').value = S.project.title || '';
    $('#pDocType').value = S.project.doc_type || '毕业初稿';
    $('#pDegree').value = S.project.degree || '本科';
    $('#pWords').value = S.project.words || 10000;
    $('#pTemplate').value = S.project.school_template || '通用';
    $('#pMaterial').value = S.project.material || '';
    renderDocFields(S.project.doc_type, (S.project.meta || {}).doc_fields || {});

    $('#uploadBadges').innerHTML = (S.uploads || []).map((u) =>
      `<span class="pill pill-muted">${esc(u.filename)} · ${u.chars || 0} 字</span>`
    ).join('');

    const plan = (S.project.meta || {}).plan;
    const pBox = $('#planDisplay');
    if (!plan) {
      pBox.innerHTML = '<div class="muted">尚未生成研究规划。可点击「运行规划智能体 (Mode A)」或通过 Mode B 外部提交。</div>';
    } else {
      const glossary = (plan.glossary || []).map((g) => {
        const vs = (g.variants || []).length ? ` ← ${g.variants.join(' / ')}` : '';
        return `<span class="glossary-tag" title="${esc(g.definition || '')}">${esc(g.canonical)}${esc(vs)}</span>`;
      }).join('');
      const inv = (plan.invariants || []).map((x) => `<li>${esc(x)}</li>`).join('');
      const inn = (plan.innovations || []).map((x) => `<li>${esc(x)}</li>`).join('');
      const route = (plan.technical_route || []).join(' → ');
      pBox.innerHTML = `
        <div class="plan-sec"><strong>学科 / 范式：</strong><span class="pill">${esc(plan.discipline || '-')}</span> <span class="pill pill-muted">${esc(plan.paradigm || '-')}</span></div>
        <div class="plan-sec"><strong>研究缺口：</strong>${esc(plan.gap || '（无）')}</div>
        ${inn ? `<div class="plan-sec"><strong>创新点：</strong><ul style="margin:4px 0 0;padding-left:18px">${inn}</ul></div>` : ''}
        ${route ? `<div class="plan-sec"><strong>研究/技术路线：</strong>${esc(route)}</div>` : ''}
        ${inv ? `<div class="plan-sec"><strong>全文一致性约束：</strong><ul style="margin:4px 0 0;padding-left:18px">${inv}</ul></div>` : ''}
        ${glossary ? `<div class="plan-sec"><strong>动态术语表：</strong><div class="plan-tags">${glossary}</div></div>` : ''}
      `;
    }
    syncOutlineBanners();
    renderOutlineEditor();
  }

  function renderOutlineEditor() {
    const box = $('#outlineEditor');
    if (!S.outlineDraft.length) {
      box.innerHTML = '<div class="empty-hint">暂无大纲，可生成默认骨架或运行规划智能体</div>';
      return;
    }
    box.innerHTML = S.outlineDraft.map((row, idx) => `
      <div class="outline-row lvl-${row.level}" data-oidx="${idx}">
        <select data-okey="level">
          <option value="1" ${row.level == 1 ? 'selected' : ''}>一级</option>
          <option value="2" ${row.level == 2 ? 'selected' : ''}>二级</option>
          <option value="3" ${row.level == 3 ? 'selected' : ''}>三级</option>
          <option value="4" ${row.level == 4 ? 'selected' : ''}>四级</option>
        </select>
        <input data-okey="heading" type="text" value="${esc(row.heading)}" placeholder="章节标题" />
        <input data-okey="target_words" type="number" min="100" max="10000" value="${esc(row.target_words)}" />
        <input data-okey="intent" type="text" value="${esc(row.intent || '')}" placeholder="写作意图" />
        <div class="btn-group">
          <button class="btn btn-xs btn-ghost" data-omove="-1" title="上移">↑</button>
          <button class="btn btn-xs btn-ghost" data-omove="1" title="下移">↓</button>
          <button class="btn btn-xs btn-ghost" data-odel="1" title="删除">✕</button>
        </div>
      </div>
    `).join('');
    $$('.outline-row', box).forEach((el) => {
      const idx = Number(el.dataset.oidx);
      $$('[data-okey]', el).forEach((inp) => {
        inp.addEventListener('change', () => {
          const k = inp.dataset.okey;
          S.outlineDraft[idx][k] = (k === 'level' || k === 'target_words') ? Number(inp.value) : inp.value;
          S.outlineDirty = true;
          if (k === 'level') el.className = `outline-row lvl-${S.outlineDraft[idx].level}`;
        });
      });
      $$('[data-omove]', el).forEach((b) => {
        b.addEventListener('click', () => {
          const dir = Number(b.dataset.omove);
          const to = idx + dir;
          if (to < 0 || to >= S.outlineDraft.length) return;
          [S.outlineDraft[idx], S.outlineDraft[to]] = [S.outlineDraft[to], S.outlineDraft[idx]];
          S.outlineDirty = true;
          syncOutlineBanners();
          renderOutlineEditor();
        });
      });
      $('[data-odel]', el).addEventListener('click', () => {
        S.outlineDraft.splice(idx, 1);
        S.outlineDirty = true;
        syncOutlineBanners();
        renderOutlineEditor();
      });
    });
  }


  /* ================================================================ Tab 3: Write */
  function renderWriteTab() {
    if (!S.project) return;
    const nav = $('#sectionNav');
    if (!S.sections.length) {
      nav.innerHTML = '<div class="empty-hint">暂无大纲</div>';
      $('#sectionEditorEmpty').classList.remove('hidden');
      $('#sectionEditorForm').classList.add('hidden');
    } else {
      nav.innerHTML = S.sections.map((s) => {
        const chars = countChars(s.content);
        const active = s.id === S.selectedSecId ? ' active' : '';
        const curAttr = active ? ' aria-current="true"' : '';
        const dotColor = chars >= 80 ? '#059669' : '#cbd5e1';
        return `<button type="button" class="sec-nav-item lvl-${s.level}${active}" data-sid="${esc(s.id)}"${curAttr}>
          <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
            <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${dotColor};margin-right:5px"></span>
            ${esc(s.heading)}
          </span>
          <span class="muted" style="font-size:11px;white-space:nowrap">${chars}/${s.target_words}</span>
        </button>`;
      }).join('');
      $$('.sec-nav-item', nav).forEach((el) => {
        el.addEventListener('click', async () => {
          const nextId = el.dataset.sid;
          if (nextId === S.selectedSecId) return;
          if (S.secDirty) flushCurrentSectionDraft();
          if (S.secDirty && !(await uiConfirm('当前章节有未保存的本地修改（已暂存本地草稿），确定切换吗？', { title: '未保存修改提示', okText: '仍要切换' }))) {
            return;
          }
          S.secDirty = false;
          S.selectedSecId = nextId;
          renderWriteTab();
        });
      });

      const cur = S.sections.find((s) => s.id === S.selectedSecId) || S.sections[0];
      S.selectedSecId = cur.id;
      $('#sectionEditorEmpty').classList.add('hidden');
      $('#sectionEditorForm').classList.remove('hidden');
      const serverContent = cur.content || '';
      const serverHeading = cur.heading || '';
      const serverWords = Number(cur.target_words) || 600;
      const serverIntent = cur.intent || '';
      const draft = U.loadDraft ? U.loadDraft(cur.id) : null;
      const draftChanged = !!(draft && (
        draft.content !== serverContent
        || (typeof draft.heading === 'string' && draft.heading !== serverHeading)
        || (draft.target_words !== undefined && Number(draft.target_words) !== serverWords)
        || (typeof draft.intent === 'string' && draft.intent !== serverIntent)
      ));
      const hint = $('#seDraftHint');
      const applyDraftFields = (d) => {
        $('#seContent').value = d.content;
        $('#seHeading').value = typeof d.heading === 'string' ? d.heading : serverHeading;
        $('#seTargetWords').value = d.target_words !== undefined ? Number(d.target_words) || serverWords : serverWords;
        $('#seIntent').value = typeof d.intent === 'string' ? d.intent : serverIntent;
      };
      if (draftChanged) {
        const hasBaseConflict = typeof draft.baseContent === 'string' && draft.baseContent !== serverContent;
        if (hasBaseConflict) {
          $('#seHeading').value = serverHeading;
          $('#seTargetWords').value = serverWords;
          $('#seIntent').value = serverIntent;
          $('#seContent').value = serverContent;
          S.secDirty = false;
          if (hint) {
            hint.innerHTML = `检测到本地有与服务端版本冲突的旧草稿 · <button id="btnUseConflictDraft" type="button" class="link-btn">改用旧草稿</button> · <button id="btnDiscardDraft" type="button" class="link-btn">丢弃旧草稿</button>`;
            $('#btnUseConflictDraft')?.addEventListener('click', () => {
              applyDraftFields(draft);
              S.secDirty = true;
              $('#seCharCount').textContent = `${countChars(draft.content)} 字`;
              $('#seUnsavedBadge')?.classList.remove('hidden');
              refreshEditorPreview();
              toast('已载入旧草稿（确认后请手动保存）');
            });
            $('#btnDiscardDraft')?.addEventListener('click', () => {
              U.clearDraft?.(cur.id);
              S.secDirty = false;
              renderWriteTab();
            });
          }
        } else {
          applyDraftFields(draft);
          S.secDirty = true;
          if (hint) {
            hint.innerHTML = `已自动恢复本地未保存草稿 · <button id="btnDiscardDraft" type="button" class="link-btn">丢弃草稿</button>`;
            $('#btnDiscardDraft')?.addEventListener('click', () => {
              U.clearDraft?.(cur.id);
              S.secDirty = false;
              renderWriteTab();
            });
          }
        }
      } else {
        $('#seHeading').value = serverHeading;
        $('#seTargetWords').value = serverWords;
        $('#seIntent').value = serverIntent;
        $('#seContent').value = serverContent;
        S.secDirty = false;
        if (hint) hint.textContent = '';
      }
      $('#seCharCount').textContent = `${countChars($('#seContent').value)} 字`;
      $('#seUnsavedBadge')?.classList.toggle('hidden', !S.secDirty);
      refreshEditorPreview();
    }

    // Draft recovery banner for truncated or rejected out-of-scope AI drafts
    const meta = S.project.meta || {};
    const trunc = Array.isArray(meta.truncated_drafts)
      ? meta.truncated_drafts
      : (meta.truncated_drafts && typeof meta.truncated_drafts === 'object'
        ? Object.entries(meta.truncated_drafts).map(([k, v]) => ({ id: k, task_id: k, ...(v || {}) }))
        : []);
    const pend = Array.isArray(meta.pending_drafts) ? meta.pending_drafts : [];
    const drBanner = $('#draftRecoveryBanner');
    if (drBanner) {
      if (trunc.length || pend.length) {
        drBanner.classList.remove('hidden');
        const parts = [];
        if (trunc.length) parts.push(`检测到 ${trunc.length} 份被模型截断的残稿（原稿未受损）`);
        if (pend.length) parts.push(`${pend.length} 份待确认归属的候选稿`);
        $('#draftRecoveryText').textContent = `⚠ ${parts.join('；')}`;
        $('#btnContinueTruncated')?.classList.toggle('hidden', !trunc.length);
        $('#btnApplyPendingDraft')?.classList.toggle('hidden', !pend.length);
      } else {
        drBanner.classList.add('hidden');
      }
    }

    const abs = (S.project.meta || {}).abstract || {};
    $('#absZh').value = abs.abstract_zh || '';
    $('#kwZh').value = abs.keywords_zh || '';
    $('#absEn').value = abs.abstract_en || '';
    $('#kwEn').value = abs.keywords_en || '';
  }

  /* ================================================================ Tab 4: Review */
  async function loadQuality() {
    if (!S.project) return;
    try {
      S.quality = await api(`/api/v1/projects/${S.project.id}/quality`);
      renderReviewTab();
    } catch (e) { toast(e.message, true); }
  }

  function renderReviewTab() {
    if (!S.project) return;
    const q = S.quality;
    const mBox = $('#qualityMetrics');
    if (!q) {
      mBox.innerHTML = '<div class="muted">点击「刷新机器质检」获取指标</div>';
    } else {
      const style = q.style || {};
      mBox.innerHTML = `
        <div class="metric"><div class="metric-lbl">总字数 / 目标</div><div class="metric-val">${q.total_chars} / ${q.target_words}</div></div>
        <div class="metric"><div class="metric-lbl">字数完成率</div><div class="metric-val">${q.completion}%</div></div>
        <div class="metric"><div class="metric-lbl">已引 / 已选文献</div><div class="metric-val">${q.cited_count} / ${q.reference_count}</div></div>
        <div class="metric"><div class="metric-lbl">越界角标</div><div class="metric-val" style="color:${(q.bad_citations || []).length ? 'var(--danger)' : 'var(--success)'}">${(q.bad_citations || []).length}</div></div>
        <div class="metric"><div class="metric-lbl">重复长句</div><div class="metric-val">${q.duplicate_sentence_count || 0}</div></div>
        <div class="metric"><div class="metric-lbl">套话风险分</div><div class="metric-val">${style.score ?? 0}（${esc(style.level || '-')}）</div></div>
      `;
    }

    const rev = (S.project.meta || {}).review;
    const pendRevs = Array.isArray((S.project.meta || {}).pending_revisions) ? S.project.meta.pending_revisions : [];
    const prBanner = $('#pendingRevBanner');
    if (prBanner) {
      if (pendRevs.length) {
        prBanner.classList.remove('hidden');
        $('#pendingRevText').textContent = `尚有 ${pendRevs.length} 个带意见章节未在上一批返修中处理，可点击右侧按钮继续接力返修。`;
      } else {
        prBanner.classList.add('hidden');
      }
    }
    const rBox = $('#reviewSummary');
    if (rev) {
      rBox.classList.remove('hidden');
      rBox.innerHTML = `<strong>LLM 审稿结论：</strong><span class="pill ${rev.verdict === 'pass' ? 'pill-ok' : 'pill-warn'}">${esc(rev.verdict)}</span> ${esc(rev.summary || '')}`;
    } else {
      rBox.classList.add('hidden');
    }

    const combined = [];
    if (rev && Array.isArray(rev.issues)) {
      rev.issues.forEach((it) => combined.push({ ...it, src: '审稿智能体' }));
    }
    if (q && Array.isArray(q.issues)) {
      q.issues.forEach((it) => combined.push({ ...it, src: '机器质检' }));
    }
    const iList = $('#issuesList');
    if (!combined.length) {
      const sugs = q?.style?.suggestions || [];
      iList.innerHTML = sugs.length
        ? sugs.map((s) => `<div class="issue-card info"><strong>表达建议：</strong>${esc(s)}</div>`).join('')
        : '<div class="empty-hint">未发现一致性或质检问题</div>';
    } else {
      const extraSugs = (q?.style?.suggestions || []).map((s) =>
        `<div class="issue-card info"><strong>[表达建议]</strong> ${esc(s)}</div>`
      ).join('');
      iList.innerHTML = combined.map((it) => `
        <div class="issue-card ${esc(it.severity || 'warning')}">
          <div>
            <span class="pill pill-muted">${esc(it.src)}</span>
            <span class="pill ${it.severity === 'error' ? 'pill-err' : 'pill-warn'}">${esc(it.type || '问题')}</span>
            ${it.section ? `<strong>${esc(it.section)}</strong>` : ''}
          </div>
          <div style="margin-top:4px">${esc(it.detail || '')}</div>
          ${it.fix ? `<div class="issue-fix">建议：${esc(it.fix)}</div>` : ''}
        </div>
      `).join('') + extraSugs;
    }
  }

  /* ================================================================ Tab 5: Export */
  async function loadActivities() {
    if (!S.project) return;
    try {
      S.activities = await api(`/api/v1/projects/${S.project.id}/activities`);
      renderExportTab();
    } catch (e) { toast(e.message, true); }
  }

  function renderExportTab() {
    if (!S.project) return;
    $('#expTemplate').value = S.project.school_template || '通用';
    renderExportChecklistAndHistory();
    const usage = S.manifest?.usage || { breakdown: [], total_tokens: 0, calls: 0 };
    const uWrap = $('#usageTableWrap');
    if (!usage.breakdown || !usage.breakdown.length) {
      uWrap.innerHTML = '<div class="empty-hint">暂无大模型调用记录（外部 Agent 模式不计入此处）</div>';
    } else {
      uWrap.innerHTML = `<table class="data-table">
        <thead><tr><th>阶段</th><th>模型</th><th>调用次数</th><th>输入 Tokens</th><th>输出 Tokens</th><th>合计</th></tr></thead>
        <tbody>${usage.breakdown.map((r) => `<tr>
          <td>${esc(r.stage)}</td><td>${esc(r.model)}</td><td>${r.calls}</td>
          <td>${r.prompt_tokens || 0}</td><td>${r.completion_tokens || 0}</td><td><strong>${r.total_tokens || 0}</strong></td>
        </tr>`).join('')}</tbody>
      </table>`;
    }

    const logBox = $('#activityLog');
    if (!S.activities.length) {
      logBox.innerHTML = '<div class="empty-hint">暂无活动日志</div>';
    } else {
      logBox.innerHTML = [...S.activities].reverse().map((a) => {
        const ts = a.created_at ? new Date(a.created_at * 1000).toLocaleString() : '';
        return `<div class="act-row">
          <span class="muted">${esc(ts)}</span>
          <span><span class="pill pill-muted">${esc(a.stage || '-')}</span></span>
          <strong>${esc(a.actor || '')}</strong>
          <span>${esc(a.detail || a.action || '')}</span>
        </div>`;
      }).join('');
    }
  }



  /* ================================================================ Wire ES Modules */
  const _ctx = {
    S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb, fillSelect,
    uiConfirm, uiPrompt,
    loadConfig, getLlmConfigSig, refreshMe, loadMeta, loadProjects, loadProject, refreshSilent,
    switchTab, copyText, safeUrl, countChars, recommendedWordsFor,
    safeGetStorage, safeSetStorage, safeRemoveStorage,
    ONBOARD_DONE_KEY, GUIDE_HIDE_KEY,
  };
  const {
    renderOnboarding, maybeAutoOpenOnboarding, openOnboarding, closeOnboarding,
    renderOnboardingLiveStatus, renderGuideStrip, createDemoProject,
  } = createOnboardingModule(_ctx);
  const { renderLiteratureTab, renderReferences, renderSearchResults } = createLiteratureModule(_ctx);
  const {
    openSettingsModal, saveSettings, testLlmConnection, openCreditsModal, openTokensModal, refreshTokensList,
    loadAdminOverview, loadAdminUsers, loadAdminRedeemCodes, openAdminModal,
    openTemplatesModal, refreshTemplatesList,
  } = createAccountAdminModule(_ctx);
  const {
    refreshEditorPreview, renderExportChecklistAndHistory, openModeB, submitModeB,
    startJobTimer, updateJobProgress, stopJobTimer,
  } = createEditorToolsModule(_ctx);
  const { syncLandingState, bindAuthForms, showBootError, hideBootError } = createLandingModule({
    S, $, $$, api, toast, isWeb, showAppShell, bootWorkspace, switchTab, openModal, closeModal,
  });
  let doExport = async () => {};

  /* ================================================================ Event Binding */
  function bindEvents() {
    $$('[data-close]').forEach((el) => {
      el.addEventListener('click', () => closeModal(el.dataset.close));
    });
    $$('.modal').forEach((m) => {
      m.addEventListener('click', (e) => {
        if (e.target !== m || m.id === 'modalDialog') return;
        if (m.id === 'modalOnboarding') closeOnboarding(false);
        else closeModal(m.id);
      });
    });

    bindDialogEvents();

    $('#btnOpenLanding')?.addEventListener('click', () => showAuthView(true));
    $('#btnEnterWorkspace')?.addEventListener('click', () => showAppShell());
    $('#btnOpenGuide')?.addEventListener('click', () => openOnboarding(0));
    $('#btnWelcomeGuide')?.addEventListener('click', () => openOnboarding(0));
    $('#btnGuideOpenModal')?.addEventListener('click', () => openOnboarding(0));
    $('#btnGuideAction')?.addEventListener('click', () => {
      if (typeof S.guideAction === 'function') S.guideAction();
    });
    $('#btnDismissGuide')?.addEventListener('click', () => {
      safeSetStorage(GUIDE_HIDE_KEY, '1');
      renderGuideStrip();
      toast('已收起引导条，可在「📖 新手引导」第 4 步恢复');
    });
    $('#btnRestoreGuideStrip')?.addEventListener('click', () => {
      safeRemoveStorage(GUIDE_HIDE_KEY);
      $('#onboardRestoreWrap')?.classList.add('hidden');
      renderGuideStrip();
      toast('已恢复顶部引导条');
    });
    $('#btnCloseOnboard')?.addEventListener('click', () => closeOnboarding(false));
    $('#btnOnboardSkip')?.addEventListener('click', () => closeOnboarding(false));
    $('#btnOnboardPrev')?.addEventListener('click', () => {
      S.onboardStep = Math.max(0, S.onboardStep - 1);
      renderOnboarding();
    });
    $('#btnOnboardNext')?.addEventListener('click', () => {
      if (S.onboardStep >= 3) {
        closeOnboarding(false);
      } else {
        S.onboardStep += 1;
        renderOnboarding();
      }
    });
    $$('#onboardStepper .onboard-step-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        S.onboardStep = Number(btn.dataset.ostep);
        renderOnboarding();
      });
    });
    $('#btnOnboardCreate')?.addEventListener('click', () => {
      closeOnboarding(true);
      $('#newTitle').value = '';
      $('#newMaterial').value = '';
      openModal('modalCreate');
    });
    $('#btnOnboardDemo')?.addEventListener('click', (e) => createDemoProject(e.currentTarget));
    $('#btnWelcomeDemo')?.addEventListener('click', (e) => createDemoProject(e.currentTarget));
    $('#btnOnboardSettings')?.addEventListener('click', () => {
      closeOnboarding(true);
      openSettingsModal();
    });
    $('#btnOpenSettings').addEventListener('click', openSettingsModal);
    $('#btnMobileSidebar')?.addEventListener('click', () => {
      setMobileSidebar(!$('#appLayout')?.classList.contains('sidebar-open'));
    });
    $('#btnCloseMobileSidebar')?.addEventListener('click', () => setMobileSidebar(false));
    $('#sidebarBackdrop')?.addEventListener('click', () => setMobileSidebar(false));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && $('#appLayout')?.classList.contains('sidebar-open')) setMobileSidebar(false);
    });
    $('#btnWelcomeSettings').addEventListener('click', openSettingsModal);
    $('#btnSaveSettings').addEventListener('click', saveSettings);
    $('#btnTestLlm')?.addEventListener('click', testLlmConnection);
    $('#btnChangePwd')?.addEventListener('click', async () => {
      const oldPwd = $('#chgOldPwd').value;
      const newPwd = $('#chgNewPwd').value;
      if (!oldPwd || newPwd.length < 8) { toast('请输入原密码及至少 8 位新密码', true); return; }
      try {
        await api('/api/v1/me/change-password', {
          method: 'POST', body: { old_password: oldPwd, new_password: newPwd },
        });
        $('#chgOldPwd').value = '';
        $('#chgNewPwd').value = '';
        toast('密码修改成功');
      } catch (err) { toast(err.message, true); }
    });
    $('#btnOpenLegalAuth')?.addEventListener('click', () => openModal('modalLegal'));
    $('#btnOpenLegalFooter')?.addEventListener('click', () => openModal('modalLegal'));
    $('#btnAdminCleanup')?.addEventListener('click', async () => {
      if (!(await uiConfirm('确认清理 30 天前的过期令牌/验证码/历史任务事件及 7 天前的旧导出文件？', { title: '清理过期数据', okText: '确认清理' }))) return;
      try {
        const res = await api('/api/v1/admin/cleanup?days=30&export_days=7', { method: 'POST' });
        toast(`清理完成：令牌 ${res.refresh_tokens}、验证码 ${res.email_verifications}、事件 ${res.job_events}、旧导出 ${res.old_exports}`);
      } catch (e) { toast(e.message, true); }
    });
    $('#btnEstimateRun')?.addEventListener('click', async () => {
      if (!S.project) return;
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/estimate`, {
          method: 'POST', body: { stages: ['plan', 'literature', 'write', 'review', 'edit'] },
        });
        const modeTxt = res.billing_mode === 'platform'
          ? `预计消耗 ${res.estimated_credits_min}～${res.estimated_credits_max} 积分（当前余额 ${res.current_balance}）`
          : `当前为 ${res.billing_mode === 'byok' ? 'BYOK 自有密钥' : '本地'}模式（不消耗平台积分）`;
        toast(`预估 Token：${res.estimated_tokens_min}～${res.estimated_tokens_max} · ${modeTxt}`);
      } catch (e) { toast(e.message, true); }
    });
    $('#tplDocxInput')?.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('file', file);
      try {
        const t = await api('/api/v1/templates/extract-docx', { method: 'POST', formData: fd });
        $('#tplName').value = t.name || '';
        $('#tplDesc').value = t.description || '';
        $('#tplTitleFont').value = t.title_font || '黑体';
        $('#tplBodyFont').value = t.body_font || '宋体';
        $('#tplEnFont').value = t.en_font || 'Times New Roman';
        $('#tplSize').value = t.size || 12;
        $('#tplLine').value = t.line || 1.5;
        $('#tplIndent').value = t.indent ?? 2;
        $('#tplMarginTB').value = t.margin_top_cm || 2.54;
        $('#tplMarginLR').value = t.margin_left_cm || 3.17;
        toast(`已提取：${(t.extracted_fields || []).join('、') || '基础参数'}，核对后点「保存模板」即可`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        e.target.value = '';
      }
    });
    $('#btnSaveEditRef')?.addEventListener('click', async () => {
      if (!S.editingRefId) return;
      const title = $('#erTitle').value.trim();
      if (title.length < 2) { toast('题名至少 2 个字', true); return; }
      try {
        await api(`/api/v1/references/${S.editingRefId}`, {
          method: 'PATCH',
          body: {
            title,
            authors: $('#erAuthors').value.trim(),
            source: $('#erSource').value.trim(),
            year: $('#erYear').value.trim(),
            kind: $('#erKind').value,
            volume: $('#erVolume').value.trim(),
            issue: $('#erIssue').value.trim(),
            pages: $('#erPages').value.trim(),
            doi: $('#erDoi').value.trim(),
            url: $('#erUrl').value.trim(),
            abstract: $('#erAbstract').value.trim(),
          },
        });
        closeModal('modalEditRef');
        await refreshSilent(S.project.id);
        toast('文献题录已更新');
      } catch (err) { toast(err.message, true); }
    });
    $('#btnOpenTemplates').addEventListener('click', openTemplatesModal);
    $('#creditBadge').addEventListener('click', openCreditsModal);
    $('#btnOpenTokens').addEventListener('click', openTokensModal);
    $('#btnOpenAdmin').addEventListener('click', openAdminModal);
    $('#btnLogout').addEventListener('click', async () => {
      try { await api('/api/v1/auth/logout', { method: 'POST' }); } catch {}
      showAuthView();
      toast('已退出登录');
    });

    // Auth view tabs, forms & landing scanner controls
    bindAuthForms();

    // PAT creation
    $('#btnCreatePat').addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/me/tokens', {
          method: 'POST',
          body: { name: $('#patName').value.trim() || 'External Agent' },
        });
        $('#patName').value = '';
        const box = $('#patRevealBox');
        box.classList.remove('hidden');
        box.innerHTML = `<div style="font-size:12px;margin-bottom:6px"><strong>请立即复制保存（关闭后不再显示明文）：</strong></div>
          <div style="display:flex;gap:8px;align-items:center">
            <code style="flex:1;word-break:break-all">${esc(res.token)}</code>
            <button id="btnCopyPat" class="btn btn-xs btn-primary" type="button">复制</button>
          </div>`;
        $('#btnCopyPat').addEventListener('click', () => copyText(res.token, '已复制 PAT 令牌'));
        await refreshTokensList();
      } catch (e) { toast(e.message, true); }
    });

    // Admin actions
    $('#btnSaveAdminSettings').addEventListener('click', async () => {
      try {
        await api('/api/v1/admin/settings', {
          method: 'PUT',
          body: {
            initial_user_credits: Number($('#admInitCredits').value),
            min_start_credits: Number($('#admMinCredits').value),
            allow_signup: $('#admAllowSignup').checked,
            require_email_verification: $('#admRequireEmail').checked,
            llm_run_rate_limit_per_hour: Number($('#admRunRateLimit')?.value) || 12,
          },
        });
        await Promise.all([loadMeta(), loadAdminOverview()]);
        toast('运营参数已保存并立即生效');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnSearchUsers').addEventListener('click', () => loadAdminUsers($('#admUserQuery').value.trim()));

    $('#btnSaveTemplate').addEventListener('click', async () => {
      try {
        await api('/api/v1/templates', {
          method: 'POST',
          body: {
            name: $('#tplName').value.trim(),
            description: $('#tplDesc').value.trim(),
            title_font: $('#tplTitleFont').value.trim(),
            body_font: $('#tplBodyFont').value.trim(),
            en_font: $('#tplEnFont').value.trim(),
            size: $('#tplSize').value.trim() === '' ? 12 : Number($('#tplSize').value),
            line: $('#tplLine').value.trim() === '' ? 1.5 : Number($('#tplLine').value),
            indent: $('#tplIndent').value.trim() === '' ? 2 : Number($('#tplIndent').value),
            margin_top_cm: $('#tplMarginTB').value.trim() === '' ? 2.54 : Number($('#tplMarginTB').value),
            margin_bottom_cm: $('#tplMarginTB').value.trim() === '' ? 2.54 : Number($('#tplMarginTB').value),
            margin_left_cm: $('#tplMarginLR').value.trim() === '' ? 3.17 : Number($('#tplMarginLR').value),
            margin_right_cm: $('#tplMarginLR').value.trim() === '' ? 3.17 : Number($('#tplMarginLR').value),
          },
        });
        $('#tplName').value = '';
        await refreshTemplatesList();
        toast('模板已保存');
      } catch (e) { toast(e.message, true); }
    });

    // Create project
    let newWordsTouched = false;
    $('#newWords')?.addEventListener('input', () => { newWordsTouched = true; });
    const syncNewWords = () => {
      if (newWordsTouched) return;
      $('#newWords').value = recommendedWordsFor($('#newDocType').value, $('#newDegree').value);
    };
    $('#newDocType')?.addEventListener('change', syncNewWords);
    const openCreate = () => {
      newWordsTouched = false;
      $('#newTitle').value = '';
      $('#newMaterial').value = '';
      syncNewWords();
      openModal('modalCreate');
    };
    $('#btnNewProject').addEventListener('click', openCreate);
    $('#btnWelcomeCreate').addEventListener('click', openCreate);
    $('#newDegree').addEventListener('change', syncNewWords);
    $('#btnConfirmCreate').addEventListener('click', async () => {
      const title = $('#newTitle').value.trim();
      if (title.length < 2) { toast('标题至少 2 个字', true); return; }
      try {
        const proj = await api('/api/v1/projects', {
          method: 'POST',
          body: {
            title,
            doc_type: $('#newDocType').value,
            degree: $('#newDegree').value,
            words: Number($('#newWords').value) || 10000,
            school_template: $('#newTemplate').value,
            material: $('#newMaterial').value,
          },
        });
        closeModal('modalCreate');
        await loadProjects();
        await loadProject(proj.id);
        toast('项目已创建');
      } catch (e) { toast(e.message, true); }
    });

    // Pipeline & Console
    $('#btnRunAll').addEventListener('click', async () => {
      const hasProse = S.sections.some((s) => (s.content || '').trim().length > 0);
      if (hasProse) {
        const pick = await uiChoice(
          '检测到项目已有写好的正文章节！\n\n• 点「重写全部」：覆盖全部章节（原稿自动留存历史快照）\n• 点「仅补空白」：保留已有手稿，只补写空白章节',
          { title: '一键全流程确认', primaryText: '重写全部', secondaryText: '仅补空白', cancelText: '取消' },
        );
        if (pick === 'cancel') return;
        startRun(['plan', 'literature', 'write', 'review', 'edit'], { only_empty: pick === 'secondary' });
        return;
      }
      startRun(['plan', 'literature', 'write', 'review', 'edit'], { only_empty: true });
    });
    $('#btnCancelJob').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/run/cancel`, { method: 'POST' });
        toast('已发送取消指令');
      } catch (e) { toast(e.message, true); }
    });
    $('#consoleToggle').addEventListener('click', (e) => {
      if (e.target.closest('#btnClearConsole')) return;
      S.consoleOpen = !S.consoleOpen;
      $('#consoleBody').classList.toggle('hidden', !S.consoleOpen);
      $('#consoleArrow').textContent = S.consoleOpen ? '▾' : '▸';
    });
    $('#btnClearConsole').addEventListener('click', () => { $('#consoleBody').innerHTML = ''; });

    // Tabs
    $$('.tab', $('#mainTabs')).forEach((b) => b.addEventListener('click', () => switchTab(b.dataset.tab)));

    // Tab 1: Plan
    $('#pDocType').addEventListener('change', () => {
      renderDocFields($('#pDocType').value, collectDocFields());
    });
    $('#btnSaveProject').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}`, {
          method: 'PATCH',
          body: {
            title: $('#pTitle').value.trim(),
            doc_type: $('#pDocType').value,
            degree: $('#pDegree').value,
            words: Number($('#pWords').value) || 10000,
            school_template: $('#pTemplate').value,
            material: $('#pMaterial').value,
            doc_fields: collectDocFields(),
          },
        });
        await loadProjects();
        await refreshSilent(S.project.id);
        toast('课题信息已保存');
      } catch (e) { toast(e.message, true); }
    });
    $('#pFileInput').addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file || !S.project) return;
      const localMat = $('#pMaterial').value;
      if (localMat !== (S.project.material || '')) {
        try {
          await api(`/api/v1/projects/${S.project.id}`, {
            method: 'PATCH', body: { material: localMat },
          });
          S.project.material = localMat;
        } catch (saveErr) {
          e.target.value = '';
          toast(`上传前保存手写素材失败：${saveErr.message}`, true);
          return;
        }
      }
      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/uploads`, { method: 'POST', formData: fd });
        e.target.value = '';
        await refreshSilent(S.project.id);
        if (res.warning || res.chars === 0) {
          toast(res.warning || `未能从「${file.name}」提取到文字`, !res.summarized);
        } else {
          toast(`已解析并并入素材：${file.name}（${res.merged_chars || res.chars} 字）`);
        }
      } catch (err) {
        e.target.value = '';
        toast(err.message, true);
      }
    });
    $('#btnRunPlan').addEventListener('click', () => startRun(['plan']));
    $('#btnModeBPlan').addEventListener('click', () => openModeB('plan'));
    $('#btnDefaultOutline').addEventListener('click', async () => {
      if (!S.project) return;
      const hasProse = S.sections.some((s) => (s.content || '').trim().length > 0);
      if (hasProse && !(await uiConfirm('当前项目已有撰写好的正文，重新生成默认大纲会替换现有结构（系统将自动备份，可随时撤销）。确定继续吗？', { title: '生成默认大纲', okText: '继续生成' }))) {
        return;
      }
      try {
        await api(`/api/v1/projects/${S.project.id}/outline/default`, {
          method: 'POST', body: { confirm: hasProse },
        });
        await refreshSilent(S.project.id);
        toast(hasProse ? '已生成默认大纲（旧稿已备份，可点「撤销上次大纲替换」恢复）' : '已生成默认大纲骨架');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnRestoreOutline')?.addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline/restore`, { method: 'POST' });
        await refreshSilent(S.project.id);
        toast('已恢复上次大纲及全部原稿');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnRestoreOrphans')?.addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline/orphans/restore`, { method: 'POST' });
        await refreshSilent(S.project.id);
        toast('已将未匹配旧章节恢复至大纲末尾');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnClearOrphans')?.addEventListener('click', async () => {
      if (!S.project || !(await uiConfirm('确认不再保留这些未匹配旧章节？（已存的历史版本仍可留存）', { title: '清除待确认章节', okText: '确认清除' }))) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline/orphans`, { method: 'DELETE' });
        await refreshSilent(S.project.id);
        toast('已清除待确认提示');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnAddOutlineRow').addEventListener('click', () => {
      S.outlineDraft.push({ level: 2, heading: '新章节', target_words: 600, intent: '' });
      S.outlineDirty = true;
      syncOutlineBanners();
      renderOutlineEditor();
    });
    $('#btnSaveOutline').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline`, {
          method: 'PUT', body: { outline: S.outlineDraft },
        });
        S.outlineDirty = false;
        await refreshSilent(S.project.id);
        toast('大纲已保存');
      } catch (e) {
        if (e.status === 409) {
          if (!(await uiConfirm(`${e.message}\n\n确认删除这些章节？（系统会自动备份至「待恢复旧章节」及撤销栈，可随时找回）`, { title: '确认删除含稿章节', okText: '确认删除' }))) return;
          try {
            await api(`/api/v1/projects/${S.project.id}/outline`, {
              method: 'PUT', body: { outline: S.outlineDraft, confirm_delete: true },
            });
            S.outlineDirty = false;
            await refreshSilent(S.project.id);
            toast('大纲已保存（被移除的含稿章节已备份，可随时恢复）');
          } catch (err2) { toast(err2.message, true); }
          return;
        }
        toast(e.message, true);
      }
    });

    ({ doExport } = bindEditorAndExportEvents({
      S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb,
      uiConfirm, uiPrompt, uiChoice,
      countChars, recommendedWordsFor, loadProjects, loadProject, refreshSilent, refreshMe,
      loadQuality, loadActivities, startRun, collectEditorDraft,
      renderReferences, renderSearchResults, refreshEditorPreview, renderExportChecklistAndHistory,
      openModeB, submitModeB, openCreditsModal, loadAdminRedeemCodes, copyText,
    }));
  }

  document.addEventListener('DOMContentLoaded', init);
