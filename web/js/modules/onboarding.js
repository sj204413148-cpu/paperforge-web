/* 文枢 v2.6.1 — 新手引导弹窗、动态引导条与零消耗示例项目模块 */
export function createOnboardingModule(ctx) {
  const {
    S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb, countChars, loadConfig, loadProjects, loadProject, switchTab, safeGetStorage, safeSetStorage, safeRemoveStorage, ONBOARD_DONE_KEY, GUIDE_HIDE_KEY
  } = ctx;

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
    if (step === 2) {
      const ruleEl = $('#onboardRefRule');
      if (ruleEl) {
        const minRefs = Number(S.manifest?.min_refs || 8);
        ruleEl.innerHTML = `<strong>先文献，后写作（当前模板建议 ≥${minRefs} 篇，以学校要求为准）：</strong>正文只会引用已勾选的真实文献编号，先备齐文献能大幅减少缺引与越界角标。`;
      }
    }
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

    const minRefs = Number(S.manifest?.min_refs || 5);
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
    } else if (selectedRefs < minRefs) {
      badge.textContent = '步骤 2/5';
      title.textContent = `当前已选真实文献 ${selectedRefs} 篇（建议 ≥${minRefs} 篇）`;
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



  return { renderOnboarding, maybeAutoOpenOnboarding, openOnboarding, closeOnboarding, renderOnboardingLiveStatus, renderGuideStrip, createDemoProject };
}
