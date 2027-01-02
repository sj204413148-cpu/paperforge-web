/* PaperForge v2 — Zero-build Modular Native JS Workbench */
(() => {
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
    llmVerified: false,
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
    es: null,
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

  async function api(path, { method = 'GET', body, formData, _retried = false } = {}) {
    const opts = { method, headers: {}, credentials: 'same-origin' };
    if (formData) {
      opts.body = formData;
    } else if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    if (resp.status === 401 && S.meta?.auth_required && !_retried && !path.startsWith('/api/v1/auth/')) {
      const rResp = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'same-origin' });
      if (rResp.ok) {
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

  function openModal(id) { $('#' + id).classList.remove('hidden'); }
  function closeModal(id) { $('#' + id).classList.add('hidden'); }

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

  function showAuthView(previewOnly = false) {
    if (!previewOnly) {
      closeStream();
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
    window.scrollTo({ top: 0 });
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  function showAppShell() {
    $('#authView').classList.add('hidden');
    $('#appLayout').classList.remove('hidden');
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

  async function init() {
    bindEvents();
    await loadMeta();
    if (isWeb()) {
      try {
        await refreshMe();
      } catch {
        showAuthView();
        return;
      }
    }
    await bootWorkspace();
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

  async function loadConfig() {
    S.config = await api('/api/v1/config');
    const badge = $('#llmBadge');
    if (S.config.llm_ready) {
      badge.className = S.llmVerified ? 'badge ok' : 'badge warn';
      const modeLbl = S.config.effective_mode === 'byok'
        ? 'BYOK'
        : (isWeb() ? '平台模型' : '内置智能体');
      const stateLbl = S.llmVerified ? '已连通' : '已填写/未测';
      badge.textContent = `${modeLbl} · ${stateLbl} · ${S.config.llm_model}`;
    } else {
      badge.className = 'badge warn';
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
    S.project = null;
    $('#welcomeView').classList.remove('hidden');
    $('#workspaceView').classList.add('hidden');
    $('#projectSummary').classList.add('hidden');
    renderProjectList();
  }

  async function loadProject(pid) {
    try {
      const data = await api(`/api/v1/projects/${pid}`);
      S.project = data.project;
      S.sections = data.sections || [];
      S.references = data.references || [];
      S.uploads = data.uploads || [];
      S.manifest = data.manifest;
      S.job = data.job;
      S.searchResults = [];
      S.secDirty = false;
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

  /* ================================================================ Onboarding Wizard & Guide Strip */
  function renderOnboardingLiveStatus() {
    const box = $('#onboardLiveStatus');
    if (!box) return;
    const web = isWeb();
    const ready = !!S.config?.llm_ready;
    const model = S.config?.llm_model || '';
    const isByok = S.config?.effective_mode === 'byok';

    if (web && ready) {
      if (isByok) {
        box.className = 'onboard-live-banner ok';
        box.innerHTML = `✅ <strong>环境已就绪：</strong>你已启用 <strong>BYOK 自有密钥</strong>（${esc(model)}），运行智能体不消耗平台积分，随时可以直接开写。`;
      } else {
        const bal = S.user?.credit_balance ?? 0;
        box.className = 'onboard-live-banner ok';
        box.innerHTML = `✅ <strong>环境已就绪：</strong>当前为 Web 体验模式，默认模型 <code>${esc(model)}</code>，账户可用余额 <strong>${bal} 积分</strong>。也可随时在右上角切换 BYOK。`;
      }
    } else if (web && !ready) {
      box.className = 'onboard-live-banner warn';
      box.innerHTML = `⚠️ <strong>尚未配置可用模型：</strong>平台当前未启用默认模型，请点右上角「⚙ 模型与数据源」开启 BYOK 填写自有 Key，或直接使用零成本 <strong>Mode B 外部协作</strong>。`;
    } else if (!web && ready) {
      box.className = 'onboard-live-banner ok';
      box.innerHTML = `✅ <strong>本地模式已就绪：</strong>已检测到可用模型 <code>${esc(model)}</code>，无需登录即可使用 Mode A 一键全自动流水线。`;
    } else {
      box.className = 'onboard-live-banner warn';
      box.innerHTML = `💡 <strong>当前为免 API 模式：</strong>暂未检测到 API Key。你可以直接用 <strong>Mode B 外部协作</strong> 或零消耗示例项目熟悉流程，也可点右上角「⚙ 模型与数据源」填入 Key。`;
    }
  }

  function renderOnboarding() {
    const total = 4;
    const step = Math.max(0, Math.min(total - 1, S.onboardStep));
    S.onboardStep = step;

    const counter = $('#onboardStepCounter');
    if (counter) counter.textContent = `${step + 1} / ${total}`;

    $$('#onboardStepper .onboard-step-btn').forEach((btn) => {
      const idx = Number(btn.dataset.ostep);
      btn.classList.toggle('active', idx === step);
      btn.classList.toggle('done', idx < step);
    });
    $$('#modalOnboarding .onboard-pane').forEach((pane) => {
      pane.classList.toggle('hidden', Number(pane.dataset.opane) !== step);
    });

    if (step === 0) renderOnboardingLiveStatus();
    if (step === 3) {
      const hidden = safeGetStorage(GUIDE_HIDE_KEY) === '1';
      $('#onboardRestoreWrap')?.classList.toggle('hidden', !hidden);
    }

    const prevBtn = $('#btnOnboardPrev');
    const nextBtn = $('#btnOnboardNext');
    if (prevBtn) prevBtn.disabled = step === 0;
    if (nextBtn) nextBtn.textContent = step === total - 1 ? '开始使用 ✓' : '下一步 →';
  }

  function openOnboarding(step = 0) {
    S.onboardStep = step;
    const chk = $('#onboardDontShow');
    if (chk) chk.checked = safeGetStorage(ONBOARD_DONE_KEY) === '1' || step === 0;
    renderOnboarding();
    openModal('modalOnboarding');
  }

  function closeOnboarding(forcePersist = false) {
    if (forcePersist || $('#onboardDontShow')?.checked) {
      safeSetStorage(ONBOARD_DONE_KEY, '1');
    } else {
      safeRemoveStorage(ONBOARD_DONE_KEY);
    }
    closeModal('modalOnboarding');
  }

  function maybeAutoOpenOnboarding() {
    if (safeGetStorage(ONBOARD_DONE_KEY) === '1') return;
    if ($('#appLayout')?.classList.contains('hidden')) return;
    const hasOpenModal = $$('.modal:not(.hidden)').length > 0;
    if (hasOpenModal) return;
    setTimeout(() => {
      if ($('#appLayout')?.classList.contains('hidden')) return;
      if ($$('.modal:not(.hidden)').length > 0) return;
      openOnboarding(0);
    }, 260);
  }

  function focusWorkspaceElement(selector) {
    setTimeout(() => {
      const el = $(selector);
      if (!el) return;
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      el.focus?.({ preventScroll: true });
    }, 80);
  }

  function renderGuideStrip() {
    const strip = $('#guideStrip');
    if (!strip) return;
    if (!S.project || safeGetStorage(GUIDE_HIDE_KEY) === '1') {
      strip.classList.add('hidden');
      return;
    }

    const badge = $('#guideStepBadge');
    const title = $('#guideTitle');
    const desc = $('#guideDesc');
    const btn = $('#btnGuideAction');

    const isRunning = S.job && (S.job.status === 'running' || S.job.status === 'queued');
    const secTotal = S.sections.length;
    const writtenCount = S.sections.filter((s) => countChars(s.content) >= 80).length;
    const selectedRefs = S.references.filter((r) => r.selected).length;
    const hasReview = !!((S.project.meta || {}).review);
    const badCites = (S.quality?.bad_citations || []).length;
    const keyHint = !S.config?.llm_ready ? '（当前未配 API Key，可用默认骨架 / Mode B 或点右上角配置）' : '';

    strip.classList.remove('hidden', 'is-running', 'is-done');

    if (isRunning) {
      strip.classList.add('is-running');
      badge.textContent = '运行中';
      title.textContent = '智能体正在后台协作执行任务';
      desc.textContent = '可在下方实时控制台查看进度与动态 Prompt，支持随时取消。';
      btn.textContent = '查看控制台';
      S.guideAction = () => {
        S.consoleOpen = true;
        $('#consoleBody')?.classList.remove('hidden');
        $('#consoleArrow') && ($('#consoleArrow').textContent = '▾');
        focusWorkspaceElement('#consoleWrap');
      };
    } else if (secTotal === 0) {
      badge.textContent = '步骤 1/5';
      title.textContent = '先搭建论文大纲与研究规划';
      desc.textContent = `在「1. 课题与规划」确认题目与模板后，点「生成默认大纲骨架」或运行规划智能体。${keyHint}`;
      btn.textContent = '去规划大纲 →';
      S.guideAction = () => {
        switchTab('plan');
        focusWorkspaceElement('#btnDefaultOutline');
      };
    } else if (selectedRefs < 5) {
      badge.textContent = '步骤 2/5';
      title.textContent = `当前已选真实文献 ${selectedRefs} 篇（建议 ≥10 篇）`;
      desc.textContent = '在「2. 真实文献」检索 OpenAlex / Crossref，或直接用知网批量粘贴导入真实题录。';
      btn.textContent = '去备齐文献 →';
      S.guideAction = () => {
        switchTab('literature');
        focusWorkspaceElement('#btnSearchLit');
      };
    } else if (writtenCount < secTotal) {
      badge.textContent = '步骤 3/5';
      title.textContent = `章节已完成 ${writtenCount} / ${secTotal} 节`;
      desc.textContent = `前往「3. 章节写作」一键并发写完空白章节，或用 Mode B 分片包零成本回填。${keyHint}`;
      btn.textContent = '去写空白章节 →';
      S.guideAction = () => {
        switchTab('write');
        focusWorkspaceElement('#btnWriteEmpty');
      };
    } else if (!hasReview || badCites > 0) {
      badge.textContent = '步骤 4/5';
      title.textContent = badCites > 0
        ? `发现 ${badCites} 处越界引用角标，建议立即清理`
        : '正文初稿已齐，建议做一次审稿与引用体检';
      desc.textContent = '在「4. 审稿与质检」运行体检，并点一次「按术语表自动统一」与「重排引用顺序」。';
      btn.textContent = '去审稿质检 →';
      S.guideAction = () => {
        switchTab('review');
        focusWorkspaceElement('#btnRefreshQuality');
      };
    } else {
      strip.classList.add('is-done');
      badge.textContent = '步骤 5/5';
      title.textContent = '全流程已就绪，可统合润色并导出规范 Word';
      desc.textContent = '在「5. 统合与导出」选择学校专属模板（如贵州师大）下载带三线表与参考文献的 .docx。';
      btn.textContent = '去导出 Word →';
      S.guideAction = () => {
        switchTab('export');
        focusWorkspaceElement('#btnExportDocx');
      };
    }
  }

  async function createDemoProject(triggerBtn) {
    if (S.demoCreating) return;
    S.demoCreating = true;
    const origText = triggerBtn ? triggerBtn.textContent : '';
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = '正在创建示例项目…';
    }
    try {
      const docTypes = Object.keys(S.meta?.doc_types || {});
      const docType = docTypes.includes('毕业初稿') ? '毕业初稿' : (docTypes[0] || '毕业初稿');
      const tplNames = (S.meta?.templates || []).map((t) => t.name);
      const schoolTpl = tplNames.includes('通用') ? '通用' : (tplNames[0] || '通用');
      const degKeys = Object.keys(S.meta?.degree_profiles || {});
      const degree = degKeys.includes('本科') ? '本科' : (degKeys[0] || '本科');

      const proj = await api('/api/v1/projects', {
        method: 'POST',
        body: {
          title: '基于多智能体协作的学术文献综述质量提升研究（体验示例）',
          doc_type: docType,
          degree,
          words: 8000,
          school_template: schoolTpl,
          material: '【零消耗体验示例说明】\n研究背景：探索多智能体协作在文献检索、分片写作与一致性校验中的提质效果。\n核心思路：1. 对比单模型长文生成与多智能体流水线的引用幻觉率；2. 基于真实题录库开展引用核验；3. 给出学术写作工作台的人机协同实践建议。\n提示：本项目未调用任何大模型，不消耗 Token 或积分，可放心点击各 Tab 熟悉操作。',
        },
      });

      await api(`/api/v1/projects/${proj.id}/outline/default`, { method: 'POST' });

      await api(`/api/v1/projects/${proj.id}/references`, {
        method: 'POST',
        body: {
          items: [
            {
              title: 'Attention Is All You Need',
              authors: 'Vaswani A, Shazeer N, Parmar N, et al.',
              source: 'Advances in Neural Information Processing Systems',
              year: '2017',
              volume: '30',
              pages: '5998-6008',
              lang: 'en',
              kind: '会议论文',
              selected: true,
              origin: 'demo',
            },
            {
              title: 'Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks',
              authors: 'Lewis P, Perez E, Piktus A, et al.',
              source: 'Advances in Neural Information Processing Systems',
              year: '2020',
              volume: '33',
              pages: '9459-9474',
              lang: 'en',
              kind: '会议论文',
              selected: true,
              origin: 'demo',
            },
            {
              title: '信息与文献 参考文献著录规则: GB/T 7714—2015',
              authors: '全国信息与文献标准化技术委员会',
              source: '中国标准出版社',
              year: '2015',
              lang: 'zh',
              kind: '标准',
              selected: true,
              origin: 'demo',
            },
          ],
        },
      });

      safeRemoveStorage(GUIDE_HIDE_KEY);
      if (!$('#modalOnboarding')?.classList.contains('hidden')) {
        closeOnboarding(true);
      }
      await loadProjects();
      await loadProject(proj.id);
      switchTab('plan');
      toast('已创建零消耗示例项目，含默认大纲与 3 条经典文献');
    } catch (e) {
      toast(`创建示例项目失败：${e.message}`, true);
    } finally {
      S.demoCreating = false;
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = origText;
      }
    }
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
      return `<div class="proj-item${active}" data-pid="${esc(p.id)}">
        <div style="min-width:0;flex:1">
          <div class="proj-item-title">${esc(p.title)}</div>
          <div class="proj-item-meta">${esc(p.doc_type)} · ${esc(p.degree)} · ${esc(p.words)} 字</div>
        </div>
        <button class="proj-del" data-del="${esc(p.id)}" title="删除项目">✕</button>
      </div>`;
    }).join('');
    $$('.proj-item', box).forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.closest('.proj-del')) return;
        loadProject(el.dataset.pid);
      });
    });
    $$('.proj-del', box).forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const pid = btn.dataset.del;
        if (!confirm('确认删除该项目及其全部文献、章节和日志？')) return;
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
  }

  function closeStream() {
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

    const parse = (e) => {
      try {
        const obj = JSON.parse(e.data || '{}');
        if (typeof obj.seq === 'number' && obj.seq > S.lastSeq) S.lastSeq = obj.seq;
        S.sseRetry = 0;
        return obj;
      } catch { return {}; }
    };

    es.addEventListener('quota_exceeded', (e) => {
      const d = parse(e);
      appendConsole('QUOTA', 'error', d.message || '平台积分已耗尽');
      if (isWeb()) refreshMe().catch(() => {});
    });

    es.addEventListener('job_start', (e) => {
      const d = parse(e);
      appendConsole('JOB', 'start', `启动阶段：${(d.stages || []).join(' → ')}`);
    });
    es.addEventListener('stage_start', (e) => {
      const d = parse(e);
      appendConsole(d.stage || 'STAGE', 'start', `进入「${d.role || d.stage}」阶段`);
    });
    es.addEventListener('stage_skip', (e) => {
      const d = parse(e);
      appendConsole(d.stage || 'SKIP', '', `跳过：${d.message || ''}`);
    });
    es.addEventListener('write_plan', (e) => {
      const d = parse(e);
      appendConsole('WRITE', 'start', `并发拆分为 ${d.count || 0} 个独立上下文分片任务`);
    });
    es.addEventListener('agent', (e) => {
      const d = parse(e);
      const cls = d.status === 'done' ? 'done' : (d.status === 'error' ? 'error' : 'start');
      appendConsole(d.agent || d.role || d.stage, cls, d.message || d.status, d.prompt || '');
    });
    es.addEventListener('stage_done', async (e) => {
      const d = parse(e);
      appendConsole(d.stage || 'STAGE', 'done', `阶段完成（${d.seconds ?? 0}s）`);
      if (S.project && S.project.id === pid) await refreshSilent(pid);
    });
    es.addEventListener('job_done', async (e) => {
      const d = parse(e);
      S.sseFinished = true;
      $('#consoleDot').className = 'dot done';
      $('#consoleStatus').textContent = '任务全部完成';
      appendConsole('DONE', 'done', '流水线执行完成');
      closeStream();
      if (S.project && S.project.id === pid) await loadProject(pid);
      if (isWeb()) await refreshMe().catch(() => {});
      const receipt = $('#runReceiptBanner');
      if (receipt) {
        const creditPart = (isWeb() && d.credits_used !== undefined && d.credits_used !== null && d.credits_used > 0)
          ? ` · 本次消耗 ${d.credits_used} 积分（剩余 ${d.balance_after ?? S.user?.credit_balance ?? 0} 积分）`
          : '';
        $('#runReceiptText').textContent = `✅ 流水线执行完成${creditPart}`;
        receipt.classList.remove('hidden');
      }
      if ($('#optAutoExport')?.checked && S.project && S.project.id === pid) {
        await doExport('docx');
      } else {
        toast('多智能体任务完成');
      }
    });
    es.addEventListener('job_cancelled', async () => {
      S.sseFinished = true;
      $('#consoleDot').className = 'dot';
      $('#consoleStatus').textContent = '任务已取消';
      appendConsole('CANCEL', '', '任务已由用户取消');
      closeStream();
      if (S.project && S.project.id === pid) await loadProject(pid);
      if (isWeb()) await refreshMe().catch(() => {});
    });
    es.addEventListener('job_error', async (e) => {
      S.sseFinished = true;
      const d = parse(e);
      $('#consoleDot').className = 'dot error';
      $('#consoleStatus').textContent = '任务异常结束';
      appendConsole('ERROR', 'error', d.message || '执行失败');
      closeStream();
      if (S.project && S.project.id === pid) await loadProject(pid);
      if (isWeb()) await refreshMe().catch(() => {});
      toast(d.message || '任务执行失败', true);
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
          await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'same-origin' }).catch(() => {});
        }
        try {
          const st = await api(`/api/v1/projects/${pid}`);
          const job = st.job;
          if (!job || !['queued', 'running'].includes(job.status)) {
            S.sseFinished = true;
            await loadProject(pid);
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
      S.searchResults = [];
      S.secDirty = false;
      if ($('#sQuery')) $('#sQuery').value = S.project.title || '';
      if ($('#searchResults')) $('#searchResults').innerHTML = '';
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
    const meta = S.project.meta || {};
    const hasBackup = !!((meta.outline_backup || {}).sections || []).length;
    $('#btnRestoreOutline')?.classList.toggle('hidden', !hasBackup);
    const orphans = meta.orphaned_sections || [];
    const oBanner = $('#orphanedBanner');
    if (oBanner) {
      oBanner.classList.toggle('hidden', !orphans.length);
      if (orphans.length) {
        $('#orphanedText').textContent = `重新规划后有 ${orphans.length} 个含正文的旧章节未被匹配（${orphans.map((x) => x.heading).join('、')}），已安全保留，不会丢失。`;
      }
    }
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
          if (k === 'level') el.className = `outline-row lvl-${S.outlineDraft[idx].level}`;
        });
      });
      $$('[data-omove]', el).forEach((b) => {
        b.addEventListener('click', () => {
          const dir = Number(b.dataset.omove);
          const to = idx + dir;
          if (to < 0 || to >= S.outlineDraft.length) return;
          [S.outlineDraft[idx], S.outlineDraft[to]] = [S.outlineDraft[to], S.outlineDraft[idx]];
          const meta = S.project.meta || {};
    const hasBackup = !!((meta.outline_backup || {}).sections || []).length;
    $('#btnRestoreOutline')?.classList.toggle('hidden', !hasBackup);
    const orphans = meta.orphaned_sections || [];
    const oBanner = $('#orphanedBanner');
    if (oBanner) {
      oBanner.classList.toggle('hidden', !orphans.length);
      if (orphans.length) {
        $('#orphanedText').textContent = `重新规划后有 ${orphans.length} 个含正文的旧章节未被匹配（${orphans.map((x) => x.heading).join('、')}），已安全保留，不会丢失。`;
      }
    }
    renderOutlineEditor();
        });
      });
      $('[data-odel]', el).addEventListener('click', () => {
        S.outlineDraft.splice(idx, 1);
        const meta = S.project.meta || {};
    const hasBackup = !!((meta.outline_backup || {}).sections || []).length;
    $('#btnRestoreOutline')?.classList.toggle('hidden', !hasBackup);
    const orphans = meta.orphaned_sections || [];
    const oBanner = $('#orphanedBanner');
    if (oBanner) {
      oBanner.classList.toggle('hidden', !orphans.length);
      if (orphans.length) {
        $('#orphanedText').textContent = `重新规划后有 ${orphans.length} 个含正文的旧章节未被匹配（${orphans.map((x) => x.heading).join('、')}），已安全保留，不会丢失。`;
      }
    }
    renderOutlineEditor();
      });
    });
  }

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
    if (!S.searchResults.length) {
      box.innerHTML = '<div class="empty-hint">未检索到匹配结果</div>';
      return;
    }
    box.innerHTML = S.searchResults.map((it, idx) => {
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
        const dotColor = chars >= 80 ? '#059669' : '#cbd5e1';
        return `<div class="sec-nav-item lvl-${s.level}${active}" data-sid="${esc(s.id)}">
          <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
            <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${dotColor};margin-right:5px"></span>
            ${esc(s.heading)}
          </span>
          <span class="muted" style="font-size:11px;white-space:nowrap">${chars}/${s.target_words}</span>
        </div>`;
      }).join('');
      $$('.sec-nav-item', nav).forEach((el) => {
        el.addEventListener('click', () => {
          const nextId = el.dataset.sid;
          if (nextId === S.selectedSecId) return;
          if (S.secDirty && !confirm('当前章节有未保存的本地修改（已暂存本地草稿），确定切换吗？')) {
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
      $('#seHeading').value = cur.heading || '';
      $('#seTargetWords').value = cur.target_words || 600;
      $('#seIntent').value = cur.intent || '';
      const serverContent = cur.content || '';
      const draft = U.loadDraft ? U.loadDraft(cur.id) : null;
      const hint = $('#seDraftHint');
      if (draft && draft.content !== serverContent) {
        $('#seContent').value = draft.content;
        S.secDirty = true;
        if (hint) {
          hint.innerHTML = `已自动恢复本地未保存草稿 · <button id="btnDiscardDraft" type="button" class="link-btn">丢弃草稿</button>`;
          $('#btnDiscardDraft')?.addEventListener('click', () => {
            U.clearDraft?.(cur.id);
            S.secDirty = false;
            renderWriteTab();
          });
        }
      } else {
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
    const trunc = Array.isArray(meta.truncated_drafts) ? meta.truncated_drafts : [];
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

  /* ================================================================ Modals: Settings, Credits, PAT & Admin */
  async function openSettingsModal() {
    const web = isWeb();
    $('#webByokBanner').classList.toggle('hidden', !web);
    $('#localOnlyTimeout').classList.toggle('hidden', web);
    $('#localOnlyConcurrency').classList.toggle('hidden', web);
    $('#localSourcesCard').classList.toggle('hidden', web);
    $('#changePwdBox')?.classList.toggle('hidden', !web);
    if ($('#llmTestResult')) $('#llmTestResult').textContent = '';
    $('#settingsModalTitle').textContent = web ? '个人模型与 BYOK 设置' : '模型与数据源设置';

    if (web) {
      const c = await api('/api/v1/me/llm-config');
      S.llmConfig = c;
      $('#cfgUseByok').checked = !!c.use_byok;
      $('#webPlatformHint').textContent = c.platform_llm_ready
        ? `未开启 BYOK 时将使用平台默认模型（${c.platform_model}）并按实际 Token 扣减积分。`
        : '平台当前未配置默认模型，请开启 BYOK 并填写您自己的 HTTPS API 接口与密钥。';
      $('#cfgBaseUrl').value = c.base_url || '';
      $('#cfgApiKey').value = '';
      $('#cfgApiKey').placeholder = c.has_api_key ? '已加密保存（留空保留）' : 'sk-...';
      $('#cfgClearKey').checked = false;
      $('#cfgModel').value = c.llm_model || 'deepseek-chat';
      const sm = c.stage_models || {};
      $('#cfgMPlan').value = sm.plan || '';
      $('#cfgMLit').value = sm.literature || '';
      $('#cfgMWrite').value = sm.write || '';
      $('#cfgMReview').value = sm.review || '';
      $('#cfgMEdit').value = sm.edit || '';
      openModal('modalSettings');
      return;
    }

    await loadConfig();
    const c = S.config;
    $('#cfgBaseUrl').value = c.llm_base_url || '';
    $('#cfgApiKey').value = '';
    $('#cfgApiKey').placeholder = c.has_api_key ? '已保存密钥（留空保留）' : 'sk-...';
    $('#cfgClearKey').checked = false;
    $('#cfgModel').value = c.llm_model || 'deepseek-chat';
    $('#cfgTimeout').value = c.llm_timeout || 120;
    $('#cfgConcurrency').value = c.llm_max_concurrency || 3;
    const sm = c.stage_models || {};
    $('#cfgMPlan').value = sm.plan || '';
    $('#cfgMLit').value = sm.literature || '';
    $('#cfgMWrite').value = sm.write || '';
    $('#cfgMReview').value = sm.review || '';
    $('#cfgMEdit').value = sm.edit || '';
    $('#cfgOaMail').value = c.openalex_mailto || '';
    $('#cfgCrMail').value = c.crossref_mailto || '';
    $('#cfgS2Key').value = '';
    $('#cfgS2Key').placeholder = c.has_semantic_key ? '已保存密钥（留空保留）' : '';
    if ($('#cfgClearS2Key')) $('#cfgClearS2Key').checked = false;
    const srcs = c.sources_enabled || {};
    $('#cfgSrcOa').checked = srcs.openalex !== false;
    $('#cfgSrcCr').checked = srcs.crossref !== false;
    $('#cfgSrcS2').checked = !!srcs.semantic;
    openModal('modalSettings');
  }

  async function saveSettings() {
    try {
      const stageModels = {
        plan: $('#cfgMPlan').value.trim(),
        literature: $('#cfgMLit').value.trim(),
        write: $('#cfgMWrite').value.trim(),
        review: $('#cfgMReview').value.trim(),
        edit: $('#cfgMEdit').value.trim(),
      };
      if (isWeb()) {
        const body = {
          use_byok: $('#cfgUseByok').checked,
          base_url: $('#cfgBaseUrl').value.trim(),
          api_key: $('#cfgApiKey').value.trim(),
          clear_api_key: $('#cfgClearKey').checked,
          llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
          stage_models: stageModels,
        };
        await api('/api/v1/me/llm-config', { method: 'PUT', body });
        await Promise.all([loadConfig(), refreshMe()]);
        closeModal('modalSettings');
        toast('个人模型设置已加密保存');
        return;
      }

      const patch = {
        llm_base_url: $('#cfgBaseUrl').value.trim(),
        llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
        llm_timeout: Number($('#cfgTimeout').value) || 120,
        llm_max_concurrency: Number($('#cfgConcurrency').value) || 3,
        stage_models: stageModels,
        openalex_mailto: $('#cfgOaMail').value.trim(),
        crossref_mailto: $('#cfgCrMail').value.trim(),
        sources_enabled: {
          openalex: $('#cfgSrcOa').checked,
          crossref: $('#cfgSrcCr').checked,
          semantic: $('#cfgSrcS2').checked,
        },
      };
      if ($('#cfgApiKey').value.trim()) patch.llm_api_key = $('#cfgApiKey').value.trim();
      if ($('#cfgClearKey').checked) patch.clear_api_key = true;
      if ($('#cfgS2Key').value.trim()) patch.semantic_api_key = $('#cfgS2Key').value.trim();
      if ($('#cfgClearS2Key')?.checked) patch.clear_semantic_key = true;
      await api('/api/v1/config', { method: 'POST', body: patch });
      await loadConfig();
      closeModal('modalSettings');
      toast('配置已保存');
    } catch (e) { toast(e.message, true); }
  }

  async function openCreditsModal() {
    try {
      await refreshMe();
      const rows = await api('/api/v1/me/credits/ledger?limit=100');
      $('#creditSummaryBox').innerHTML = `当前余额：<strong>${S.user?.credit_balance ?? 0} 积分</strong> · 账户：${esc(S.user?.email || '')}`;
      if (!rows.length) {
        $('#creditLedgerWrap').innerHTML = '<div class="empty-hint">暂无额度变动记录</div>';
      } else {
        $('#creditLedgerWrap').innerHTML = `<table class="data-table">
          <thead><tr><th>时间</th><th>说明</th><th>模型</th><th>变动</th><th>结余</th></tr></thead>
          <tbody>${rows.map((r) => `<tr>
            <td>${esc(new Date(r.created_at * 1000).toLocaleString())}</td>
            <td>${esc(r.reason || '')}</td>
            <td>${esc(r.model || '-')}</td>
            <td style="color:${r.delta >= 0 ? '#16a34a' : '#dc2626'}"><strong>${r.delta >= 0 ? '+' : ''}${r.delta}</strong></td>
            <td>${r.balance_after}</td>
          </tr>`).join('')}</tbody>
        </table>`;
      }
      openModal('modalCredits');
    } catch (e) { toast(e.message, true); }
  }

  async function openTokensModal() {
    $('#patRevealBox').classList.add('hidden');
    await refreshTokensList();
    openModal('modalTokens');
  }

  async function refreshTokensList() {
    const list = await api('/api/v1/me/tokens');
    if (!list.length) {
      $('#patListWrap').innerHTML = '<div class="empty-hint">暂未创建外部 Agent 令牌</div>';
      return;
    }
    $('#patListWrap').innerHTML = `<table class="data-table">
      <thead><tr><th>备注</th><th>前缀</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${list.map((t) => `<tr>
        <td>${esc(t.name)}</td>
        <td><code>${esc(t.token_prefix)}</code></td>
        <td>${t.revoked_at ? '<span class="pill pill-muted">已吊销</span>' : '<span class="pill">有效</span>'}</td>
        <td>${t.revoked_at ? '' : `<button class="btn btn-xs btn-ghost" data-pat-del="${esc(t.id)}">吊销</button>`}</td>
      </tr>`).join('')}</tbody>
    </table>`;
    $$('[data-pat-del]', $('#patListWrap')).forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/v1/me/tokens/${btn.dataset.patDel}`, { method: 'DELETE' });
          await refreshTokensList();
          toast('令牌已吊销');
        } catch (e) { toast(e.message, true); }
      });
    });
  }

  async function loadAdminRedeemCodes() {
    const wrap = $('#admRedeemListWrap');
    if (!wrap) return;
    try {
      const list = await api('/api/v1/admin/redeem-codes?limit=50');
      if (!list.length) {
        wrap.innerHTML = '<div class="empty-hint">暂无兑换码</div>';
        return;
      }
      wrap.innerHTML = `<table class="data-table">
        <thead><tr><th>兑换码</th><th>额度</th><th>状态</th><th>备注</th></tr></thead>
        <tbody>${list.map((c) => `<tr>
          <td><code>${esc(c.code)}</code></td>
          <td>${c.credits}</td>
          <td>${c.used_by ? '<span class="pill pill-muted">已使用</span>' : '<span class="pill pill-ok">可用</span>'}</td>
          <td>${esc(c.note || '-')}</td>
        </tr>`).join('')}</tbody>
      </table>`;
    } catch {}
  }

  async function openAdminModal() {
    try {
      await Promise.all([loadAdminOverview(), loadAdminUsers(''), loadAdminRedeemCodes()]);
      openModal('modalAdmin');
    } catch (e) { toast(e.message, true); }
  }

  async function loadAdminOverview() {
    const st = await api('/api/v1/admin/stats');
    $('#adminStatsGrid').innerHTML = `
      <div class="stat-tile"><div class="lbl">注册用户数</div><div class="val">${st.total_users || 0}</div></div>
      <div class="stat-tile"><div class="lbl">24h 活跃</div><div class="val">${st.daily_active_users || 0}</div></div>
      <div class="stat-tile"><div class="lbl">项目总数</div><div class="val">${st.total_projects || 0}</div></div>
      <div class="stat-tile"><div class="lbl">运行中任务</div><div class="val">${st.active_jobs || 0}</div></div>
      <div class="stat-tile"><div class="lbl">平台总 Tokens</div><div class="val">${st.platform_total_tokens || 0}</div></div>
    `;
    const cfg = st.settings || {};
    $('#admInitCredits').value = cfg.initial_user_credits ?? 50000;
    $('#admMinCredits').value = cfg.min_start_credits ?? 500;
    $('#admAllowSignup').checked = cfg.allow_signup !== false;
    $('#admRequireEmail').checked = cfg.require_email_verification !== false;
    $('#admSmtpBadge').textContent = cfg.smtp_ready ? 'SMTP 已就绪' : 'SMTP 未配置';
  }

  async function loadAdminUsers(q = '') {
    const users = await api(`/api/v1/admin/users?q=${encodeURIComponent(q)}`);
    if (!users.length) {
      $('#adminUsersWrap').innerHTML = '<div class="empty-hint">未找到匹配用户</div>';
      return;
    }
    $('#adminUsersWrap').innerHTML = `<table class="data-table">
      <thead><tr><th>邮箱</th><th>昵称</th><th>角色</th><th>状态</th><th>项目数</th><th>积分余额</th><th>操作</th></tr></thead>
      <tbody>${users.map((u) => `<tr>
        <td>${esc(u.email)}</td>
        <td>${esc(u.username)}</td>
        <td><span class="pill ${u.role === 'admin' ? '' : 'pill-muted'}">${esc(u.role)}</span></td>
        <td><span class="pill ${u.is_active ? 'pill-ok' : 'pill-err'}">${u.is_active ? '正常' : '已禁用'}</span></td>
        <td>${u.project_count || 0}</td>
        <td><strong>${u.credit_balance}</strong></td>
        <td style="white-space:nowrap">
          <button class="btn btn-xs btn-ghost" data-adm-grant="${esc(u.id)}" data-delta="10000">+1万</button>
          <button class="btn btn-xs btn-ghost" data-adm-grant="${esc(u.id)}" data-delta="50000">+5万</button>
          <button class="btn btn-xs btn-ghost" data-adm-custom="${esc(u.id)}">自定义</button>
          ${u.id === S.user?.id ? '' : `<button class="btn btn-xs btn-ghost" data-adm-status="${esc(u.id)}" data-next="${u.is_active ? '0' : '1'}">${u.is_active ? '禁用' : '解禁'}</button>`}
        </td>
      </tr>`).join('')}</tbody>
    </table>`;
    $$('[data-adm-status]', $('#adminUsersWrap')).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const nextActive = btn.dataset.next === '1';
        if (!nextActive && !confirm('确定禁用该用户？禁用后将立即踢下线并吊销其 API 令牌。')) return;
        try {
          await api(`/api/v1/admin/users/${btn.dataset.admStatus}/status`, {
            method: 'PATCH', body: { is_active: nextActive },
          });
          await loadAdminUsers($('#admUserQuery').value.trim());
          toast(nextActive ? '已解禁用户' : '已禁用用户');
        } catch (e) { toast(e.message, true); }
      });
    });
    $$('[data-adm-grant]', $('#adminUsersWrap')).forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          const delta = Number(btn.dataset.delta);
          await api(`/api/v1/admin/users/${btn.dataset.admGrant}/credits`, {
            method: 'POST', body: { delta, reason: '管理员后台发放' },
          });
          await loadAdminUsers($('#admUserQuery').value.trim());
          await refreshMe();
          toast(`已发放 ${delta} 积分`);
        } catch (e) { toast(e.message, true); }
      });
    });
    $$('[data-adm-custom]', $('#adminUsersWrap')).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const raw = prompt('请输入调整积分数（正数增加，负数扣减）：', '10000');
        if (raw === null) return;
        const delta = parseInt(raw, 10);
        if (!Number.isFinite(delta) || delta === 0) { toast('请输入非零整数', true); return; }
        try {
          await api(`/api/v1/admin/users/${btn.dataset.admCustom}/credits`, {
            method: 'POST', body: { delta, reason: '管理员自定义调整' },
          });
          await loadAdminUsers($('#admUserQuery').value.trim());
          await refreshMe();
          toast(`额度已调整 ${delta > 0 ? '+' : ''}${delta}`);
        } catch (e) { toast(e.message, true); }
      });
    });
  }

  async function openTemplatesModal() {
    await refreshTemplatesList();
    openModal('modalTemplates');
  }

  async function refreshTemplatesList() {
    const list = await api('/api/v1/templates');
    const names = list.map((t) => t.name);
    fillSelect($('#pTemplate'), names, S.project?.school_template || '通用');
    fillSelect($('#newTemplate'), names);
    fillSelect($('#expTemplate'), names, S.project?.school_template || '通用');
    $('#templatesList').innerHTML = list.map((t) => `
      <div class="tpl-item">
        <div>
          <strong>${esc(t.name)}</strong>
          ${t.builtin ? '<span class="pill pill-muted">内置</span>' : '<span class="pill">自定义</span>'}
          <div class="muted" style="font-size:12px">${esc(t.description || '')}</div>
        </div>
        ${t.builtin ? '' : `<button class="btn btn-xs btn-ghost" data-tdel="${esc(t.name)}">删除</button>`}
      </div>
    `).join('');
    $$('[data-tdel]', $('#templatesList')).forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/v1/templates/${encodeURIComponent(btn.dataset.tdel)}`, { method: 'DELETE' });
          await refreshTemplatesList();
          toast('模板已删除');
        } catch (e) { toast(e.message, true); }
      });
    });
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
        const idx = Number(btn.dataset.citeIdx || 0);
        const selRefs = S.references.filter((r) => r.selected);
        const target = selRefs[idx - 1];
        const pop = $('#citePopover');
        if (!pop || !target) return;
        const rect = btn.getBoundingClientRect();
        pop.innerHTML = `<strong>[${idx}] ${esc(target.title)}</strong><div class="muted">${esc(target.authors || '')} · ${esc(target.source || '')} (${esc(target.year || '-')})</div>${target.abstract ? `<div style="margin-top:4px">${esc(String(target.abstract).slice(0, 180))}…</div>` : ''}`;
        pop.style.left = `${Math.min(window.innerWidth - 380, Math.max(12, rect.left))}px`;
        pop.style.top = `${Math.min(window.innerHeight - 160, rect.bottom + 6)}px`;
        pop.classList.remove('hidden');
      });
    });
  }

  function renderExportChecklistAndHistory(overrideChecklist = null) {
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
          <table class="data-table">
            <thead><tr><th>版本</th><th>格式</th><th>模板</th><th>字数</th><th>导出时间</th><th>下载</th></tr></thead>
            <tbody>${hist.map((h) => `<tr>
              <td>v${h.version}${h.is_draft ? ' <span class="pill pill-warn" style="font-size:10px">草稿</span>' : ''}</td>
              <td>${esc(String(h.format || '').toUpperCase())}</td>
              <td>${esc(h.template || '-')}</td>
              <td>${h.chars || 0}</td>
              <td>${esc(U.formatTime ? U.formatTime(h.created_at) : '')}</td>
              <td><a href="${esc(h.download)}" class="btn btn-xs btn-ghost">下载</a></td>
            </tr>`).join('')}</tbody>
          </table>`;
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

  /* ================================================================ Event Binding */
  function bindEvents() {
    $$('[data-close]').forEach((el) => {
      el.addEventListener('click', () => closeModal(el.dataset.close));
    });
    $$('.modal').forEach((m) => {
      m.addEventListener('click', (e) => {
        if (e.target !== m) return;
        if (m.id === 'modalOnboarding') closeOnboarding(false);
        else m.classList.add('hidden');
      });
    });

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
    $('#btnWelcomeSettings').addEventListener('click', openSettingsModal);
    $('#btnSaveSettings').addEventListener('click', saveSettings);
    $('#btnTestLlm')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const out = $('#llmTestResult');
      btn.disabled = true;
      if (out) out.textContent = '正在探测连通性…';
      try {
        const res = await api('/api/v1/me/llm-test', {
          method: 'POST',
          body: {
            use_byok: isWeb() ? $('#cfgUseByok').checked : true,
            base_url: $('#cfgBaseUrl').value.trim(),
            api_key: $('#cfgApiKey').value.trim(),
            llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
          },
        });
        if (out) out.textContent = `✅ 连通正常（${res.model} · ${res.latency_ms}ms）`;
        S.llmVerified = true;
        loadConfig().catch(() => {});
        toast('模型接口连通测试通过');
      } catch (err) {
        if (out) out.textContent = `❌ ${err.message}`;
        toast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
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
      if (!confirm('确认清理 30 天前的过期令牌/验证码/历史任务事件及 7 天前的旧导出文件？')) return;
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

    // Auth view tabs & actions
    const setAuthErr = (msg) => {
      const box = $('#authError');
      box.textContent = msg || '';
      box.classList.toggle('hidden', !msg);
    };
    $('#authTabLogin').addEventListener('click', () => {
      setAuthErr('');
      $('#authTabLogin').classList.add('active');
      $('#authTabRegister').classList.remove('active');
      $('#authLoginForm').classList.remove('hidden');
      $('#authRegisterForm').classList.add('hidden');
      $('#authResetForm')?.classList.add('hidden');
    });
    $('#authTabRegister').addEventListener('click', () => {
      setAuthErr('');
      $('#authTabRegister').classList.add('active');
      $('#authTabLogin').classList.remove('active');
      $('#authRegisterForm').classList.remove('hidden');
      $('#authLoginForm').classList.add('hidden');
      $('#authResetForm')?.classList.add('hidden');
    });
    $('#btnForgotPwd')?.addEventListener('click', () => {
      setAuthErr('');
      $('#authLoginForm').classList.add('hidden');
      $('#authRegisterForm').classList.add('hidden');
      $('#authResetForm')?.classList.remove('hidden');
      if (!$('#rstEmail').value.trim()) $('#rstEmail').value = $('#loginEmail').value.trim();
    });
    $('#btnBackToLogin')?.addEventListener('click', () => {
      setAuthErr('');
      $('#authResetForm')?.classList.add('hidden');
      $('#authTabLogin').classList.add('active');
      $('#authTabRegister').classList.remove('active');
      $('#authLoginForm').classList.remove('hidden');
    });
    $('#btnSendResetCode')?.addEventListener('click', async () => {
      setAuthErr('');
      const email = $('#rstEmail').value.trim();
      if (!email) { setAuthErr('请先填写注册邮箱'); return; }
      const btn = $('#btnSendResetCode');
      btn.disabled = true;
      try {
        await api('/api/v1/auth/send-code', { method: 'POST', body: { email, purpose: 'reset_password' } });
        toast('如果邮箱已注册，重置验证码已发送');
        let sec = 60;
        clearInterval(S.resetCodeTimer);
        btn.textContent = `${sec}s 后重发`;
        S.resetCodeTimer = setInterval(() => {
          sec -= 1;
          if (sec <= 0) {
            clearInterval(S.resetCodeTimer);
            btn.disabled = false;
            btn.textContent = '发送验证码';
          } else {
            btn.textContent = `${sec}s 后重发`;
          }
        }, 1000);
      } catch (e) {
        btn.disabled = false;
        setAuthErr(e.message);
      }
    });
    $('#btnDoResetPwd')?.addEventListener('click', async () => {
      setAuthErr('');
      try {
        await api('/api/v1/auth/reset-password', {
          method: 'POST',
          body: {
            email: $('#rstEmail').value.trim(),
            email_code: $('#rstCode').value.trim(),
            new_password: $('#rstNewPassword').value,
          },
        });
        toast('密码已重置，请使用新密码登录');
        $('#loginEmail').value = $('#rstEmail').value.trim();
        $('#loginPassword').value = '';
        $('#authResetForm')?.classList.add('hidden');
        $('#authLoginForm').classList.remove('hidden');
      } catch (e) { setAuthErr(e.message); }
    });
    $('#btnDoLogin').addEventListener('click', async () => {
      setAuthErr('');
      try {
        await api('/api/v1/auth/login', {
          method: 'POST',
          body: { email: $('#loginEmail').value.trim(), password: $('#loginPassword').value },
        });
        await bootWorkspace();
        toast('登录成功');
      } catch (e) { setAuthErr(e.message); }
    });
    $('#btnSendCode').addEventListener('click', async () => {
      setAuthErr('');
      const email = $('#regEmail').value.trim();
      if (!email) { setAuthErr('请先填写邮箱地址'); return; }
      const btn = $('#btnSendCode');
      btn.disabled = true;
      try {
        await api('/api/v1/auth/send-code', { method: 'POST', body: { email, purpose: 'register' } });
        toast('验证码已发送，请查收邮箱');
        let sec = 60;
        clearInterval(S.codeTimer);
        btn.textContent = `${sec}s 后重发`;
        S.codeTimer = setInterval(() => {
          sec -= 1;
          if (sec <= 0) {
            clearInterval(S.codeTimer);
            btn.disabled = false;
            btn.textContent = '发送验证码';
          } else {
            btn.textContent = `${sec}s 后重发`;
          }
        }, 1000);
      } catch (e) {
        btn.disabled = false;
        setAuthErr(e.message);
      }
    });
    $('#btnDoRegister').addEventListener('click', async () => {
      setAuthErr('');
      try {
        await api('/api/v1/auth/register', {
          method: 'POST',
          body: {
            email: $('#regEmail').value.trim(),
            username: $('#regUsername').value.trim(),
            email_code: $('#regCode').value.trim(),
            password: $('#regPassword').value,
          },
        });
        await bootWorkspace();
        toast('注册成功，已自动发放新用户额度');
      } catch (e) { setAuthErr(e.message); }
    });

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
    $('#newDocType')?.addEventListener('change', () => {
      if (newWordsTouched) return;
      const dt = $('#newDocType').value;
      if (dt === '设计方案报告') $('#newWords').value = 1500;
      else if (dt === '文献综述') $('#newWords').value = 2000;
      else if (dt === '开题报告') $('#newWords').value = 2000;
      else {
        const w = S.meta?.degree_profiles?.[$('#newDegree').value]?.words;
        if (w) $('#newWords').value = w;
      }
    });
    const openCreate = () => {
      newWordsTouched = false;
      $('#newTitle').value = '';
      $('#newMaterial').value = '';
      openModal('modalCreate');
    };
    $('#btnNewProject').addEventListener('click', openCreate);
    $('#btnWelcomeCreate').addEventListener('click', openCreate);
    $('#newDegree').addEventListener('change', () => {
      if (newWordsTouched) return;
      const w = S.meta?.degree_profiles?.[$('#newDegree').value]?.words;
      if (w) $('#newWords').value = w;
    });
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
    $('#btnRunAll').addEventListener('click', () => startRun(['plan', 'literature', 'write', 'review', 'edit']));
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
      const fd = new FormData();
      fd.append('file', file);
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/uploads`, { method: 'POST', formData: fd });
        e.target.value = '';
        await refreshSilent(S.project.id);
        if (res.warning || res.chars === 0) {
          toast(res.warning || `未能从「${file.name}」提取到文字`, true);
        } else {
          toast(`已解析并并入素材：${file.name}（${res.chars} 字）`);
        }
      } catch (err) { toast(err.message, true); }
    });
    $('#btnRunPlan').addEventListener('click', () => startRun(['plan']));
    $('#btnModeBPlan').addEventListener('click', () => openModeB('plan'));
    $('#btnDefaultOutline').addEventListener('click', async () => {
      if (!S.project) return;
      const hasProse = S.sections.some((s) => (s.content || '').trim().length > 0);
      if (hasProse && !confirm('当前项目已有撰写好的正文，重新生成默认大纲会替换现有结构（系统将自动备份，可随时撤销）。确定继续吗？')) {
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
      if (!S.project || !confirm('确认不再保留这些未匹配旧章节？（已存的历史版本仍可留存）')) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline/orphans`, { method: 'DELETE' });
        await refreshSilent(S.project.id);
        toast('已清除待确认提示');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnAddOutlineRow').addEventListener('click', () => {
      S.outlineDraft.push({ level: 2, heading: '新章节', target_words: 600, intent: '' });
      const meta = S.project.meta || {};
    const hasBackup = !!((meta.outline_backup || {}).sections || []).length;
    $('#btnRestoreOutline')?.classList.toggle('hidden', !hasBackup);
    const orphans = meta.orphaned_sections || [];
    const oBanner = $('#orphanedBanner');
    if (oBanner) {
      oBanner.classList.toggle('hidden', !orphans.length);
      if (orphans.length) {
        $('#orphanedText').textContent = `重新规划后有 ${orphans.length} 个含正文的旧章节未被匹配（${orphans.map((x) => x.heading).join('、')}），已安全保留，不会丢失。`;
      }
    }
    renderOutlineEditor();
    });
    $('#btnSaveOutline').addEventListener('click', async () => {
      if (!S.project) return;
      try {
        await api(`/api/v1/projects/${S.project.id}/outline`, { method: 'PUT', body: { outline: S.outlineDraft } });
        await refreshSilent(S.project.id);
        toast('大纲已保存');
      } catch (e) { toast(e.message, true); }
    });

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
        toast(`已识别 ${res.format}：解析 ${res.parsed} 条，新增 ${res.added} 篇${absTip}`);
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
        toast(`${fmt}解析 ${res.parsed} 条，新增入库 ${res.added} 篇${absTip}`);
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
    $('#btnModeBWrite').addEventListener('click', () => openModeB('write'));
    const saveDraftDebounced = (U.debounce ? U.debounce : (fn) => fn)((sid, val) => {
      if (sid && U.saveDraft) U.saveDraft(sid, val);
    }, 350);
    $('#seContent').addEventListener('input', () => {
      const val = $('#seContent').value;
      $('#seCharCount').textContent = `${countChars(val)} 字`;
      S.secDirty = true;
      $('#seUnsavedBadge')?.classList.remove('hidden');
      const hint = $('#seDraftHint');
      if (hint) hint.textContent = '有未保存修改（已自动暂存本地草稿）';
      saveDraftDebounced(S.selectedSecId, val);
      refreshEditorPreview();
      if ($('#seAutoSave')?.checked) autoSaveSectionDebounced();
    });
    const saveCurrentSection = async (silent = false) => {
      if (!S.selectedSecId) return false;
      try {
        await api(`/api/v1/sections/${S.selectedSecId}`, {
          method: 'PATCH',
          body: {
            heading: $('#seHeading').value.trim(),
            target_words: Number($('#seTargetWords').value) || 600,
            intent: $('#seIntent').value.trim(),
            content: $('#seContent').value,
          },
        });
        U.clearDraft?.(S.selectedSecId);
        S.secDirty = false;
        $('#seUnsavedBadge')?.classList.add('hidden');
        const hint = $('#seDraftHint');
        if (hint) hint.textContent = silent ? '已自动保存' : '已保存';
        await refreshSilent(S.project.id);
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
      const start = ta.selectionStart || ta.value.length;
      ta.value = ta.value.slice(0, start) + snippet + ta.value.slice(ta.selectionEnd || start);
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
        const start = ta.selectionStart || ta.value.length;
        ta.value = ta.value.slice(0, start) + snippet + ta.value.slice(ta.selectionEnd || start);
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
              if (!confirm('确认恢复该历史版本？当前内容会先自动备份。')) return;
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
      if (S.secDirty) {
        const savedOk = await saveCurrentSection(true);
        if (!savedOk && !confirm('当前章节自动保存失败，导出可能不包含未保存草稿。是否继续？')) return;
      }
      try {
        const res = await api(`/api/v1/projects/${S.project.id}/export`, {
          method: 'POST', body: { format, template: $('#expTemplate').value },
        });
        if (res.can_export === false && (res.warnings || []).length) {
          toast(`已作为草稿导出 v${res.version}（仍有阻断问题：${res.warnings[0]}）`, true);
        } else if ((res.missing_figures || []).length) {
          toast(`已导出 ${format.toUpperCase()} v${res.version}（缺图 ${res.missing_figures.length} 处，已插入占位）`, true);
        } else {
          toast(`已导出 ${format.toUpperCase()} v${res.version}`);
        }
        $('#exportResult').textContent = `导出成功：v${res.version} ${format.toUpperCase()}（模板：${res.template_used || $('#expTemplate').value}，${res.size} bytes，${res.chars} 字，${res.references} 篇文献）`;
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

    // v2.6: Inline selection polish + Diff modal
    const runPolish = async (ctx) => {
      try {
        toast('正在生成局部改写建议…');
        const res = await api(`/api/v1/sections/${ctx.sid}/polish`, {
          method: 'POST',
          body: {
            selected_text: ctx.selectedText,
            action: ctx.action,
            instruction: ctx.instruction || '',
            context_before: ctx.before,
            context_after: ctx.after,
          },
        });
        S.polishCtx = { ...ctx, revised: res.revised };
        const diffRows = U.computeLineDiff ? U.computeLineDiff(ctx.selectedText, res.revised) : [];
        $('#polishDiffMeta').textContent = `模型：${res.model} · 用量 ${res.total_tokens || 0} tokens${res.credits_used ? ` · 消耗 ${res.credits_used} 积分` : ''}`;
        $('#polishDiffBody').innerHTML = diffRows.map((r) => `<div class="diff-row ${r.type}">${esc(r.text)}</div>`).join('');
        openModal('modalPolishDiff');
        if (isWeb()) refreshMe().catch(() => {});
      } catch (e) { toast(e.message, true); }
    };
    $$('[data-polish]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!S.selectedSecId) return;
        const ta = $('#seContent');
        const start = ta.selectionStart || 0;
        const end = ta.selectionEnd || 0;
        const selected = ta.value.slice(start, end).trim();
        if (!selected) { toast('请先在正文框中选中一段文字', true); return; }
        const action = btn.dataset.polish;
        let instruction = '';
        if (action === 'custom') {
          instruction = prompt('请输入改写要求或导师批注：', '') || '';
          if (!instruction.trim()) return;
        }
        runPolish({
          sid: S.selectedSecId,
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
    $('#btnPolishRetry')?.addEventListener('click', () => { if (S.polishCtx) runPolish(S.polishCtx); });
    $('#btnPolishAccept')?.addEventListener('click', () => {
      const ctx = S.polishCtx;
      if (!ctx) return;
      const ta = $('#seContent');
      ta.value = ta.value.slice(0, ctx.start) + ctx.revised + ta.value.slice(ctx.end);
      ta.dispatchEvent(new Event('input'));
      closeModal('modalPolishDiff');
      toast('已采纳替换（请点击保存或等待自动保存）');
    });

    // v2.6: Draft recovery (truncated continue / pending apply / clear)
    $('#btnContinueTruncated')?.addEventListener('click', async () => {
      const trunc = (S.project?.meta || {}).truncated_drafts || [];
      if (!trunc.length || !S.project) return;
      const item = trunc[trunc.length - 1];
      const sid = item.section_id || S.selectedSecId;
      if (!sid) { toast('找不到对应章节', true); return; }
      try {
        toast('正在无缝续写截断稿…');
        const res = await api(`/api/v1/sections/${sid}/continue`, { method: 'POST', body: { draft_text: item.content || '' } });
        S.selectedSecId = sid;
        await api(`/api/v1/sections/${sid}`, { method: 'PATCH', body: { content: res.merged_text } });
        await api(`/api/v1/projects/${S.project.id}/drafts?kind=truncated`, { method: 'DELETE' });
        await loadProject(S.project.id);
        toast('已续写并保存至章节正文');
      } catch (e) { toast(e.message, true); }
    });
    $('#btnClearDrafts')?.addEventListener('click', async () => {
      if (!S.project) return;
      await api(`/api/v1/projects/${S.project.id}/drafts`, { method: 'DELETE' });
      await loadProject(S.project.id);
      toast('已清除异常稿件提示');
    });
    $('#btnApplyPendingDraft')?.addEventListener('click', async () => {
      const pend = (S.project?.meta || {}).pending_drafts || [];
      if (!pend.length || !S.selectedSecId || !S.project) return;
      if (!confirm('确定将最近一份待确认候选稿写入当前选中章节？（原稿会自动备份快照）')) return;
      await api(`/api/v1/sections/${S.selectedSecId}`, { method: 'PATCH', body: { content: pend[pend.length - 1].content || '' } });
      await api(`/api/v1/projects/${S.project.id}/drafts?kind=pending`, { method: 'DELETE' });
      await loadProject(S.project.id);
      toast('已采纳候选稿');
    });

    // v2.6: Pending revisions relay, receipt banner, quick start wizard, redeem codes
    $('#btnContinueRevisions')?.addEventListener('click', () => {
      const ids = (S.project?.meta || {}).pending_revisions || [];
      if (!ids.length) return;
      startRun(['edit'], { section_ids: ids });
    });
    $('#btnReceiptExportDocx')?.addEventListener('click', () => doExport('docx'));
    $('#btnCloseReceipt')?.addEventListener('click', () => $('#runReceiptBanner')?.classList.add('hidden'));
    $('#btnWelcomeQuick')?.addEventListener('click', () => openModal('modalQuickStart'));
    $('#btnQuickStartGo')?.addEventListener('click', async () => {
      const title = $('#qsTitle')?.value.trim();
      if (!title || title.length < 2) { toast('请输入至少 2 个字的题目', true); return; }
      try {
        const proj = await api('/api/v1/projects', {
          method: 'POST',
          body: {
            title,
            doc_type: $('#qsDocType')?.value || '毕业初稿',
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
  }

  document.addEventListener('DOMContentLoaded', init);
})();
