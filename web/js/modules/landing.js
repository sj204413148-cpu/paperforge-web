/* 文枢 v2.6.3 — 首页编辑器预览、三案例实质质检、五阶段联动预览与响应式登录弹层模块 */
export function createLandingModule(ctx) {
  const {
    S, $, $$, esc, api, toast, isWeb, showAppShell, bootWorkspace, switchTab,
    loadProject, openSettingsModal,
  } = ctx;

  const STAGE_META = [
    { key: 'plan', label: '选题与大纲规划' },
    { key: 'literature', label: '真实文献检索' },
    { key: 'write', label: '并发分片写作' },
    { key: 'review', label: '审稿与机器质检' },
    { key: 'edit', label: '统合返修与导出' },
  ];

  /* 首屏右侧可交互论文编辑器预览数据（虚构演示片段） */
  const HERO_PREVIEW_SECS = {
    s1: {
      heading: '1.2 反馈机制与学习投入的既有研究',
      html: '既有研究普遍发现，结构化形成性反馈与本科生的深层学习策略呈正向相关<span class="hep-cite">[1]</span>。然而，多数学者将横截面问卷的<mark class="diff-del">直接提升了</mark><mark class="diff-add">正相关于</mark>表述混淆为因果结论<span class="hep-cite">[2]</span>。',
      tag: '因果推断过度',
      fix: '→ 已建议修正表述并保留真实引文 [1][2]',
      reason: '检测到横截面设计下使用“直接提升”强因果动词；建议改用相关表述并交代未观测混杂因素。',
    },
    s2: {
      heading: '2.1 研究对象与抽样边界说明',
      html: '本研究对某高校教育学院大二年级 186 名本科生发放问卷，结论<mark class="diff-del">普遍适用于全国大学生群体</mark><mark class="diff-add">在当前单一院校样本中具有一定参考价值，跨校推广仍待多中心验证</mark><span class="hep-cite">[3]</span>。',
      tag: '结论超出样本范围',
      fix: '→ 已限定样本总体边界',
      reason: '单一院系便利抽样（N = 186）不具备全国推断代表性；应明确说明样本限制与外部效度边界。',
    },
    s3: {
      heading: '3.2 回归分析与边缘显著结果解读',
      html: '控制先验成绩后，同伴互评项系数 β = 0.14，<mark class="diff-del">在 p = 0.082 下具有显著正向影响</mark><mark class="diff-add">在 α = 0.05 水平下未达统计显著（p = 0.082），仅呈边缘正向趋势</mark>，指标均已归一化至 [0, 1] 区间。',
      tag: '统计结果误读',
      fix: '→ 已修正显著性表述且保留数学区间 [0, 1]',
      reason: 'p = 0.082 大于常用显著性阈值 0.05；质检引擎同时豁免归一化区间 [0, 1]，不会误删数学表达式。',
    },
  };

  /* 三种典型学术实质质检案例（虚构演示片段） */
  const QC_CASES = {
    causal: {
      label: '因果推断过度',
      badge: '检出 2 处论证与引文风险',
      heading: '2.1 数字化反馈与学习投入的关系分析',
      traceHtml: [
        '<p>相关性检验显示，平台即时反馈频次与深度学习投入得分呈中等正相关（r = 0.41）。据此，数字化反馈<mark class="diff-del">直接大幅提高了学生的学术投入水平</mark><mark class="diff-add">与学生的学术投入水平呈显著正向关联，但因果效应仍需通过准实验或纵向设计加以识别</mark><span class="hep-cite">[1]</span>。</p>',
        '<p>同时，多篇既有研究指出学习动机可能同时影响反馈使用与学业表现<mark class="diff-del">[99]</mark><mark class="diff-add">[2]</mark>，说明横截面问卷结果尚不足以排除<mark class="diff-del">其他所有无关干扰</mark><mark class="diff-add">先验成绩与自我效能等潜在混杂因素</mark>。</p>',
      ].join(''),
      reasons: [
        {
          type: '因果推断过度',
          loc: '第 1 段 · 结论句',
          desc: '原文仅报告双变量相关系数 r = 0.41，却直接推导为“大幅提高”的因果效果。',
          fix: '建议：改为相关性表述，并注明后续需采用纵向追踪或工具变量验证因果机制。',
        },
        {
          type: '越界引文核查',
          loc: '第 2 段 · 角标 [99]',
          desc: '当前题录库仅收录 2 篇核验文献，[99] 为模型幻觉越界角标；且“排除所有干扰”过于绝对。',
          fix: '建议：移除越界引用并重新关联真实文献 [2]，具体列举潜在混杂变量。',
        },
      ],
      cleanHtml: [
        '<div class="scanner-pane-tag ok">优化后 · 严谨学术成稿</div>',
        '<h4>2.1 数字化反馈与学习投入的关系分析</h4>',
        '<p>相关性检验显示，平台即时反馈频次与深度学习投入得分呈中等正相关（r = 0.41）。据此，数字化反馈<mark class="diff-add">与学生的学术投入水平呈显著正向关联，但因果效应仍需通过准实验或纵向设计加以识别</mark><mark class="diff-add">[1]</mark>。</p>',
        '<p>同时，既有研究指出学习动机可能同时影响反馈使用与学业表现<mark class="diff-add">[2]</mark>，说明横截面结果尚不足以排除<mark class="diff-add">先验成绩与自我效能等潜在混杂因素</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-ok">因果边界清晰</span><span class="pill pill-ok">越界引用 0</span><span class="pill pill-ok">GB/T 7714 顺排</span></div>',
      ].join(''),
      rawHtml: [
        '<div class="scanner-pane-tag err">优化前 · 传统一次性草稿</div>',
        '<h4>2.1 数字化反馈与学习投入的关系分析</h4>',
        '<p>相关性检验显示，平台即时反馈频次与深度学习投入得分呈中等正相关（r = 0.41）。据此，数字化反馈<mark class="diff-del">直接大幅提高了学生的学术投入水平</mark><mark class="diff-del">[1]</mark>。</p>',
        '<p>同时，多篇既有研究指出学习动机可能同时影响反馈使用与学业表现<mark class="diff-del">[99]</mark>，说明横截面问卷结果尚不足以排除<mark class="diff-del">其他所有无关干扰</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-err">强因果推断风险</span><span class="pill pill-err">越界引用 [99]</span><span class="pill pill-warn">表述绝对化</span></div>',
      ].join(''),
    },
    scope: {
      label: '结论超出样本范围',
      badge: '检出 2 处外推边界风险',
      heading: '4.1 调查结论的适用范围与讨论',
      traceHtml: [
        '<p>基于某高校计算机学院大二年级单班便利抽样（N = 186），本研究发现<mark class="diff-del">全国大学生普遍更偏好自主式线上答疑</mark><mark class="diff-add">在当前受访的单一专业年级样本中，学生对自主式线上答疑展现出较高偏好</mark><span class="hep-cite">[1]</span>。</p>',
        '<p>因此，各高校应<mark class="diff-del">全面取消线下辅导并统一改为线上模式</mark><mark class="diff-add">结合学科特征与学生基础审慎引入线上答疑作为线下辅导的互补渠道，外部效度仍需跨院校样本检验</mark><span class="hep-cite">[2]</span>。</p>',
      ].join(''),
      reasons: [
        {
          type: '样本外推过度',
          loc: '第 1 段 · 总体推断',
          desc: '样本仅覆盖单一学院大二年级的 186 人，直接推广到“全国大学生普遍规律”缺乏统计支撑。',
          fix: '建议：准确限定研究结论适用人群为“受访的单一专业年级样本”。',
        },
        {
          type: '对策建议越界',
          loc: '第 2 段 · 政策推导',
          desc: '从局部偏好调查直接提出“全面取消线下辅导”的刚性政策建议，缺乏对比实验证据。',
          fix: '建议：调整为审慎的互补性建议，并主动说明本研究在外部效度方面的局限。',
        },
      ],
      cleanHtml: [
        '<div class="scanner-pane-tag ok">优化后 · 严谨学术成稿</div>',
        '<h4>4.1 调查结论的适用范围与讨论</h4>',
        '<p>基于某高校计算机学院大二年级单班便利抽样（N = 186），本研究发现<mark class="diff-add">在当前受访的单一专业年级样本中，学生对自主式线上答疑展现出较高偏好</mark><mark class="diff-add">[1]</mark>。</p>',
        '<p>因此，各高校应<mark class="diff-add">结合学科特征与学生基础审慎引入线上答疑作为线下辅导的互补渠道，外部效度仍需跨院校样本检验</mark><mark class="diff-add">[2]</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-ok">总体边界明确</span><span class="pill pill-ok">建议克制可信</span><span class="pill pill-ok">交代研究局限</span></div>',
      ].join(''),
      rawHtml: [
        '<div class="scanner-pane-tag err">优化前 · 传统一次性草稿</div>',
        '<h4>4.1 调查结论的适用范围与讨论</h4>',
        '<p>基于某高校计算机学院大二年级单班便利抽样（N = 186），本研究发现<mark class="diff-del">全国大学生普遍更偏好自主式线上答疑</mark><mark class="diff-del">[1]</mark>。</p>',
        '<p>因此，各高校应<mark class="diff-del">全面取消线下辅导并统一改为线上模式</mark><mark class="diff-del">[2]</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-err">样本外推过度</span><span class="pill pill-warn">建议缺乏证据</span><span class="pill pill-warn">未说明局限性</span></div>',
      ].join(''),
    },
    stats: {
      label: '统计结果误读',
      badge: '检出 2 处统计口径风险',
      heading: '3.3 多元回归参数与显著性解释',
      traceHtml: [
        '<p>在控制先验学业成绩后，协作讨论时长（归一化至 [0, 1] 区间）的回归系数为 β = 0.14（p = 0.082）。结果表明协作讨论<mark class="diff-del">具有极其显著的正向促进作用</mark><mark class="diff-add">在 α = 0.05 水平下未达统计显著（p = 0.082），仅呈现出微弱的边缘正向趋势</mark><span class="hep-cite">[1]</span>。</p>',
        '<p>模型整体解释度 R² = 0.29，<mark class="diff-del">证明该模型已经完整解释了所有影响机制</mark><mark class="diff-add">表明当前变量解释了约 29% 的方差变异，其余 71% 仍受未观测因素影响</mark><span class="hep-cite">[2]</span>。</p>',
      ].join(''),
      reasons: [
        {
          type: 'p 值显著性误读',
          loc: '第 1 段 · 回归解释',
          desc: 'p = 0.082 > 0.05，不能表述为“极其显著”；同时质检已正确识别 [0, 1] 为数学区间而非引文编号。',
          fix: '建议：显式报告 α 阈值与边缘显著状态，避免夸大统计结论。',
        },
        {
          type: 'R² 解释度夸大',
          loc: '第 2 段 · 模型评估',
          desc: 'R² = 0.29 仅代表解释了约 29% 的因变量方差，不能称为“完整解释所有机制”。',
          fix: '建议：如实陈述解释力占比，并讨论剩余未解释变异的可能来源。',
        },
      ],
      cleanHtml: [
        '<div class="scanner-pane-tag ok">优化后 · 严谨学术成稿</div>',
        '<h4>3.3 多元回归参数与显著性解释</h4>',
        '<p>在控制先验学业成绩后，协作讨论时长（归一化至 [0, 1] 区间）的回归系数为 β = 0.14（p = 0.082）。结果表明协作讨论<mark class="diff-add">在 α = 0.05 水平下未达统计显著（p = 0.082），仅呈现出微弱的边缘正向趋势</mark><mark class="diff-add">[1]</mark>。</p>',
        '<p>模型整体解释度 R² = 0.29，<mark class="diff-add">表明当前变量解释了约 29% 的方差变异，其余 71% 仍受未观测因素影响</mark><mark class="diff-add">[2]</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-ok">显著性口径严谨</span><span class="pill pill-ok">数学区间 [0, 1] 保留</span><span class="pill pill-ok">方差解读准确</span></div>',
      ].join(''),
      rawHtml: [
        '<div class="scanner-pane-tag err">优化前 · 传统一次性草稿</div>',
        '<h4>3.3 多元回归参数与显著性解释</h4>',
        '<p>在控制先验学业成绩后，协作讨论时长（归一化至 [0, 1] 区间）的回归系数为 β = 0.14（p = 0.082）。结果表明协作讨论<mark class="diff-del">具有极其显著的正向促进作用</mark><mark class="diff-del">[1]</mark>。</p>',
        '<p>模型整体解释度 R² = 0.29，<mark class="diff-del">证明该模型已经完整解释了所有影响机制</mark><mark class="diff-del">[2]</mark>。</p>',
        '<div class="scanner-meta-row"><span class="pill pill-err">p 值误读</span><span class="pill pill-err">R² 解释度夸大</span><span class="pill pill-warn">缺乏未解释方差说明</span></div>',
      ].join(''),
    },
  };

  /* 五阶段动态预览面板数据 */
  const PIPELINE_PREVIEWS = {
    plan: {
      title: '01 · 选题与大纲规划预览',
      badge: '动态约束',
      desc: '自动提炼研究缺口、创新点与全文动态术语表；调整大纲时沿用章节 ID，无法匹配的旧章节进入待确认区，避免改标题丢稿。',
      rows: [
        { k: '1 绪论（含研究背景与问题提出）', v: '1,200 字 · 保留原 ID', cls: 'ok' },
        { k: '2 理论基础与文献综述', v: '2,200 字 · 绑定 [1-8]', cls: 'ok' },
        { k: '3 研究设计与变量测量', v: '2,600 字 · 含方法边界', cls: '' },
        { k: '动态术语规范：引用忠实度（禁用“引文忠实性”）', v: '0 硬编码词库', cls: 'ok' },
      ],
      foot: '提示：即使不配置 API Key，也可导出本阶段结构化提示词至外部对话模型协作。',
    },
    literature: {
      title: '02 · 真实文献检索与核验预览',
      badge: 'DOI 核验',
      desc: '并发检索 OpenAlex、Crossref 与 Semantic Scholar，并支持知网/万方/维普导出的 RefWorks、RIS、BibTeX 与 GB/T 7714 粘贴导入。',
      rows: [
        { k: 'OpenAlex 学术源', v: 'HTTP 200 · 命中 12 篇', cls: 'ok' },
        { k: 'Crossref DOI 源', v: 'HTTP 200 · 精准补全卷期页', cls: 'ok' },
        { k: '题录去重规则', v: 'DOI 优先 · 同题异 DOI 保留', cls: '' },
        { k: '缺失年份/来源条目', v: '显式标黄提醒人工复核', cls: 'issue' },
      ],
      foot: '提示：数据源失败或限流时明确展示各源状态，不会将失败伪装为“无匹配文献”。',
    },
    write: {
      title: '03 · 并发分片写作与原稿保护预览',
      badge: '快照护航',
      desc: '每片独立上下文并发生成，写入前自动保存历史快照；若模型长度截断或返回错章标题，仅保存候选稿并保留原文。',
      rows: [
        { k: '分片 1 · 第 1-2 节', v: '已完成 · 留存历史快照', cls: 'ok' },
        { k: '分片 2 · 第 3 节（模拟截断）', v: '已拦截覆盖 · 保存残稿待续写', cls: 'issue' },
        { k: '人工短草稿（1 / 79 字）', v: '仅补空模式默认严格保留', cls: 'ok' },
        { k: '长任务事件流', v: '断线后凭序号自动续接', cls: '' },
      ],
      foot: '提示：切换章节前自动暂存未保存草稿，保存时自动对比服务端版本防旧稿覆盖。',
    },
    review: {
      title: '04 · 审稿与实质质检预览',
      badge: '论证核查',
      desc: '机器检查与审稿模型双层协作：既检查跨节重复、术语混写与越界引用，也识别因果推断过度、样本外推与统计口径误读。',
      rows: [
        { k: '数学区间 [0, 1] 与数组下标 arr[1]', v: '已豁免 · 原样保留', cls: 'ok' },
        { k: '越界引用 [99] 与未核验来源', v: '已定位 · 建议修正或补录', cls: 'issue' },
        { k: '横截面相关 r = 0.41 → “直接提高”', v: '已标出论证风险与修改建议', cls: 'issue' },
        { k: '质检缓存签名', v: '绑定文稿与模板版本', cls: '' },
      ],
      foot: '提示：正文、标题或参考文献变动后，旧质检结论自动标记为待复检。',
    },
    edit: {
      title: '05 · 统合返修与高校级排版导出预览',
      badge: '原生公式',
      desc: '基于审阅意见定点返修，引用按正文首次出现顺序重排并压缩；导出支持自动目录域、原生 OMML 公式、标准三线表与图文归档包。',
      rows: [
        { k: 'Word (.docx) 交付稿', v: '含 TOC 目录域 / 分节页码', cls: 'ok' },
        { k: '原生 OMML 数学公式', v: '支持分式、矩阵与分段函数', cls: 'ok' },
        { k: '内嵌图 Markdown 与图文 ZIP', v: '避免本地裂图', cls: '' },
        { k: '导出版本并发分配', v: '原子递增 · 历史可回溯下载', cls: 'ok' },
      ],
      foot: '提示：在 Word 或 WPS 打开导出文档后，更新域即可生成最终目录与页码。',
    },
  };

  let currentQcCase = 'causal';
  let currentQcView = 'trace';
  let currentPipeStage = 'plan';

  function setAuthErr(msg = '', fieldId = '') {
    const box = $('#authError');
    if (box) {
      box.textContent = msg || '';
      box.classList.toggle('hidden', !msg);
    }
    $$('#authCard input[aria-invalid="true"]').forEach((inp) => inp.removeAttribute('aria-invalid'));
    if (msg && fieldId) {
      const target = $('#' + fieldId);
      if (target) {
        target.setAttribute('aria-invalid', 'true');
        target.focus({ preventScroll: true });
      }
    }
  }

  function setBtnLoading(btn, loading, loadingText = '处理中…') {
    if (!btn) return;
    if (loading) {
      if (!btn.dataset.origLabel) btn.dataset.origLabel = btn.textContent || '';
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      btn.classList.add('is-loading');
      btn.textContent = loadingText;
    } else {
      btn.disabled = false;
      btn.removeAttribute('aria-busy');
      btn.classList.remove('is-loading');
      if (btn.dataset.origLabel) {
        btn.textContent = btn.dataset.origLabel;
        delete btn.dataset.origLabel;
      }
    }
  }

  function switchAuthTab(tabName) {
    setAuthErr('');
    const isLogin = tabName === 'login';
    const isReg = tabName === 'register';
    const isReset = tabName === 'reset';

    const tLogin = $('#authTabLogin');
    const tReg = $('#authTabRegister');
    if (tLogin) {
      tLogin.classList.toggle('active', isLogin);
      tLogin.setAttribute('aria-selected', String(isLogin));
    }
    if (tReg) {
      tReg.classList.toggle('active', isReg);
      tReg.setAttribute('aria-selected', String(isReg));
    }
    $('#authLoginForm')?.classList.toggle('hidden', !isLogin);
    $('#authRegisterForm')?.classList.toggle('hidden', !isReg);
    $('#authResetForm')?.classList.toggle('hidden', !isReset);
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  function openAuthSheet(mode = 'login') {
    const sheet = $('#authSheetModal');
    if (!sheet) return;
    const allowReg = !$('#authTabRegister')?.classList.contains('hidden');
    const finalMode = (mode === 'register' && allowReg) ? 'register' : (mode === 'reset' ? 'reset' : 'login');
    switchAuthTab(finalMode);
    sheet.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    window.dispatchEvent(new Event('pf:ui-updated'));
    setTimeout(() => {
      const target = finalMode === 'register' ? $('#regEmail') : (finalMode === 'reset' ? $('#rstEmail') : $('#loginEmail'));
      if (target && target.offsetParent !== null) target.focus({ preventScroll: true });
    }, 60);
  }

  function closeAuthSheet() {
    const sheet = $('#authSheetModal');
    if (!sheet || sheet.classList.contains('hidden')) return;
    sheet.classList.add('hidden');
    document.body.style.overflow = '';
  }

  function startCodeCooldown(btn, timerKey) {
    let sec = 60;
    clearInterval(S[timerKey]);
    btn.disabled = true;
    btn.textContent = `${sec}s 后重发`;
    S[timerKey] = setInterval(() => {
      sec -= 1;
      if (sec <= 0) {
        clearInterval(S[timerKey]);
        btn.disabled = false;
        btn.textContent = '发送验证码';
      } else {
        btn.textContent = `${sec}s 后重发`;
      }
    }, 1000);
  }

  function renderHeroPreview(secKey) {
    const data = HERO_PREVIEW_SECS[secKey] || HERO_PREVIEW_SECS.s1;
    const bodyEl = $('#heroPreviewBody');
    const noteEl = $('#heroPreviewNote');
    $$('[data-hero-sec]').forEach((b) => {
      const active = b.dataset.heroSec === secKey;
      b.classList.toggle('is-active', active);
      b.setAttribute('aria-selected', String(active));
    });
    if (!bodyEl || !noteEl) return;
    bodyEl.classList.add('is-switching');
    setTimeout(() => {
      bodyEl.innerHTML = `<h4>${esc(data.heading)}</h4><p>${data.html}</p>`;
      noteEl.innerHTML = `<div class="hep-note-head"><span class="hep-note-tag">${esc(data.tag)}</span><span class="hep-note-fix">${esc(data.fix)}</span></div><div>${esc(data.reason)}</div>`;
      bodyEl.classList.remove('is-switching');
    }, 90);
  }

  function renderQcCase(caseKey, animate = true) {
    const c = QC_CASES[caseKey] || QC_CASES.causal;
    currentQcCase = QC_CASES[caseKey] ? caseKey : 'causal';
    $$('[data-qc-case]').forEach((b) => {
      const active = b.dataset.qcCase === currentQcCase;
      b.classList.toggle('active', active);
      b.setAttribute('aria-selected', String(active));
    });

    const traceStage = $('#qcTraceStage');
    const sliderStage = $('#scannerStage');
    const applyContent = () => {
      const badge = $('#qcTraceBadge');
      const tag = $('#qcCaseTag');
      const body = $('#qcTraceBody');
      const rlist = $('#qcReasonList');
      const clean = $('#qcCleanPane');
      const raw = $('#qcRawPane');
      if (badge) badge.textContent = c.badge;
      if (tag) tag.textContent = c.label;
      if (body) body.innerHTML = `<h4>${esc(c.heading)}</h4>${c.traceHtml}`;
      if (rlist) {
        rlist.innerHTML = c.reasons.map((r) => `
          <div class="qc-reason-card">
            <div class="qc-reason-head">
              <span class="qc-reason-type">${esc(r.type)}</span>
              <span class="qc-reason-loc">${esc(r.loc)}</span>
            </div>
            <p>${esc(r.desc)}</p>
            <div class="qc-reason-fix">${esc(r.fix)}</div>
          </div>
        `).join('');
      }
      if (clean) clean.innerHTML = c.cleanHtml;
      if (raw) raw.innerHTML = c.rawHtml;
      traceStage?.classList.remove('is-switching');
      sliderStage?.classList.remove('is-switching');
    };

    if (animate) {
      traceStage?.classList.add('is-switching');
      sliderStage?.classList.add('is-switching');
      setTimeout(applyContent, 90);
    } else {
      applyContent();
    }
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  function setQcView(viewKey) {
    currentQcView = viewKey === 'slider' ? 'slider' : 'trace';
    $$('[data-qc-view]').forEach((b) => {
      const active = b.dataset.qcView === currentQcView;
      b.classList.toggle('active', active);
      b.setAttribute('aria-selected', String(active));
    });
    $('#qcTraceStage')?.classList.toggle('hidden', currentQcView !== 'trace');
    $('#scannerStage')?.classList.toggle('hidden', currentQcView !== 'slider');
    window.dispatchEvent(new Event('pf:ui-updated'));
  }

  function renderPipelinePreview(stageKey, animate = true) {
    const data = PIPELINE_PREVIEWS[stageKey] || PIPELINE_PREVIEWS.plan;
    currentPipeStage = PIPELINE_PREVIEWS[stageKey] ? stageKey : 'plan';

    $$('#landingPipelineList .relay-step').forEach((li) => {
      const active = li.dataset.stage === currentPipeStage;
      li.classList.toggle('is-selected', active);
      li.setAttribute('aria-expanded', String(active));
    });

    const titleEl = $('#ppTitle');
    const badgeEl = $('#ppBadge');
    const contentEl = $('#ppContent');
    if (!contentEl) return;

    const apply = () => {
      if (titleEl) titleEl.textContent = data.title;
      if (badgeEl) badgeEl.textContent = data.badge;
      contentEl.innerHTML = `
        <p class="pp-desc">${esc(data.desc)}</p>
        <div class="pp-mock-box">
          ${data.rows.map((r) => `
            <div class="pp-row ${r.cls || ''}">
              <strong>${esc(r.k)}</strong>
              <span class="pp-row-meta">${esc(r.v)}</span>
            </div>
          `).join('')}
        </div>
        <div class="pp-foot">${esc(data.foot)}</div>
      `;
      contentEl.classList.remove('is-switching');
    };

    if (animate) {
      contentEl.classList.add('is-switching');
      setTimeout(apply, 110);
    } else {
      apply();
    }
  }

  function syncLandingState(previewOnly = false) {
    const canEnterDirect = previewOnly || !isWeb() || !!S.user;
    const primaryBtn = $('#btnHeroPrimary');
    const primaryLbl = $('#heroPrimaryLabel');
    const statusText = $('#heroEntryStatusText');
    const statusBox = $('#heroEntryStatus');
    const authBtn = $('#btnOpenAuthSheet');
    const enterBtn = $('#btnEnterWorkspace');
    const loginBtn = $('#btnDoLogin');
    const regBtn = $('#btnDoRegister');
    const resumeCard = $('#heroResumeCard');

    if (primaryBtn) primaryBtn.dataset.directEnter = canEnterDirect ? '1' : '0';
    if (primaryLbl) primaryLbl.textContent = canEnterDirect ? '进入写作工作台' : '进入写作工作台';
    if (authBtn) {
      authBtn.textContent = (!isWeb() || S.user) ? '账号与模式' : '登录 / 注册';
    }
    if (statusBox && statusText) {
      statusBox.classList.toggle('is-ready', canEnterDirect);
      if (!isWeb()) {
        statusText.textContent = '当前为本地单机模式，免登录直达写作工作台；数据仅保存于本机。';
      } else if (S.user) {
        statusText.textContent = `已登录：${S.user.email || S.user.username}，可随时返回工作台继续写作。`;
      } else {
        statusText.textContent = '支持先浏览示例与质检演示；点击「进入写作工作台」登录或注册即可开始。';
      }
    }

    // 「继续上次写作」卡片（仅当真实存在项目且当前可进入时显示）
    const recentProj = canEnterDirect ? (S.project || (Array.isArray(S.projects) && S.projects[0]) || null) : null;
    if (resumeCard) {
      if (recentProj && recentProj.id) {
        resumeCard.classList.remove('hidden');
        if ($('#heroResumeTitle')) $('#heroResumeTitle').textContent = recentProj.title || '未命名论文项目';
        if ($('#heroResumeMeta')) {
          const w = Number(recentProj.words || 0);
          $('#heroResumeMeta').textContent = `${recentProj.doc_type || '论文'} · ${recentProj.degree || '本科'}${w ? ` · 目标 ${w.toLocaleString()} 字` : ''}`;
        }
        if ($('#btnHeroResume')) $('#btnHeroResume').dataset.projId = recentProj.id;
      } else {
        resumeCard.classList.add('hidden');
      }
    }

    if (enterBtn) {
      enterBtn.classList.toggle('btn-secondary', canEnterDirect);
      enterBtn.classList.toggle('btn-primary', false);
    }
    if (loginBtn) {
      loginBtn.classList.toggle('btn-secondary', canEnterDirect);
      loginBtn.classList.toggle('btn-primary', !canEnterDirect);
    }
    if (regBtn) {
      regBtn.classList.toggle('btn-secondary', canEnterDirect);
      regBtn.classList.toggle('btn-primary', !canEnterDirect);
    }

    syncLandingPipeline(canEnterDirect);
  }

  function syncLandingPipeline(canEnterDirect) {
    const list = $('#landingPipelineList');
    const nextTitle = $('#landingNextTitle');
    const nextDesc = $('#landingNextDesc');
    const nextBtn = $('#btnLandingNext');
    if (!list) return;

    const stages = Array.isArray(S.manifest?.stages) ? S.manifest.stages : [];
    const jobRunning = S.job && (S.job.status === 'running' || S.job.status === 'queued');
    const jobErr = S.job && S.job.status === 'error';
    const hasRealProject = !!(S.project && stages.length);

    let firstPending = null;
    STAGE_META.forEach((meta, idx) => {
      const li = list.querySelector(`.relay-step[data-stage="${meta.key}"]`);
      if (!li) return;
      const badge = li.querySelector('[data-role="status"]');
      li.classList.remove('is-done', 'is-running', 'is-ready', 'is-blocked', 'is-stale', 'is-error');

      if (!hasRealProject) {
        if (badge) badge.textContent = `步骤 ${idx + 1}/5`;
        return;
      }

      const st = stages.find((x) => x.key === meta.key);
      const raw = String(st?.status || 'ready');
      let cls = 'is-ready';
      let txt = '○ 未开始';

      if (raw === 'done') {
        cls = 'is-done';
        txt = '✓ 已完成';
      } else if (jobRunning && String(S.job?.stage || '') === meta.key) {
        cls = 'is-running';
        txt = '进行中';
      } else if (jobErr && String(S.job?.stage || '') === meta.key) {
        cls = 'is-error';
        txt = '! 已失败';
      } else if (raw === 'stale') {
        cls = 'is-stale';
        txt = '↻ 待复检';
      } else if (raw === 'blocked') {
        cls = 'is-blocked';
        txt = '◌ 待前置';
      } else if (raw === 'partial' || raw.includes('/')) {
        cls = 'is-running';
        txt = `进行中 ${raw === 'partial' ? '' : raw}`.trim();
      }

      li.classList.add(cls);
      if (badge) badge.textContent = txt;
      if (!firstPending && raw !== 'done') firstPending = { ...meta, txt };
    });

    if (hasRealProject && firstPending) {
      renderPipelinePreview(firstPending.key, false);
    } else {
      renderPipelinePreview(currentPipeStage, false);
    }

    if (!nextTitle || !nextDesc || !nextBtn) return;
    if (hasRealProject) {
      if (firstPending) {
        nextTitle.textContent = `当前项目：${S.project.title}`;
        nextDesc.textContent = `下一步建议前往「${firstPending.label}」（${firstPending.txt}）。`;
        nextBtn.textContent = `进入「${firstPending.label}」→`;
        nextBtn.dataset.jumpStage = firstPending.key;
      } else {
        nextTitle.textContent = `当前项目：${S.project.title}`;
        nextDesc.textContent = '五个阶段均已完成，可直接返回导出页核查交付清单与下载成稿。';
        nextBtn.textContent = '前往导出 →';
        nextBtn.dataset.jumpStage = 'export';
      }
    } else if (canEnterDirect) {
      nextTitle.textContent = '起步提示：当前未载入项目进度';
      nextDesc.textContent = '进入工作台创建项目或一键载入零消耗示例后，可在此同步查看真实阶段状态。';
      nextBtn.textContent = '进入工作台 →';
      nextBtn.dataset.jumpStage = '';
    } else {
      nextTitle.textContent = '起步提示：登录后解锁完整流水线';
      nextDesc.textContent = '注册或登录工作台后，五个阶段将按你的真实项目进度显示状态。';
      nextBtn.textContent = '登录 / 注册 →';
      nextBtn.dataset.jumpStage = '__login__';
    }
  }

  function updateScanner(pos) {
    const stage = $('#scannerStage');
    const range = $('#scannerRange');
    const readout = $('#scannerReadout');
    if (!stage || !range) return;
    const clamped = Math.max(0, Math.min(100, Math.round(Number(pos))));
    const afterPct = 100 - clamped;
    stage.style.setProperty('--scan-pos', `${clamped}%`);
    range.value = String(clamped);
    range.setAttribute('aria-valuenow', String(clamped));
    range.setAttribute('aria-valuetext', `优化前 ${clamped}%，优化后 ${afterPct}%`);
    if (readout) readout.textContent = `当前：优化前 ${clamped}% / 优化后 ${afterPct}%`;
    $$('[data-scan-preset]').forEach((btn) => {
      const target = Number(btn.dataset.scanPreset);
      const isActive = Math.abs(target - clamped) <= 3;
      btn.classList.toggle('is-active', isActive);
      btn.classList.toggle('btn-secondary', isActive);
      btn.classList.toggle('btn-ghost', !isActive);
      btn.setAttribute('aria-pressed', String(isActive));
    });
  }

  function bindScannerControls() {
    const stage = $('#scannerStage');
    const range = $('#scannerRange');
    if (!stage || !range) return;
    renderQcCase('causal', false);
    setQcView('trace');
    updateScanner(range.value || 50);

    $$('[data-qc-case]').forEach((btn) => {
      btn.addEventListener('click', () => renderQcCase(btn.dataset.qcCase, true));
    });
    $$('[data-qc-view]').forEach((btn) => {
      btn.addEventListener('click', () => setQcView(btn.dataset.qcView));
    });

    range.addEventListener('input', () => updateScanner(range.value));
    range.addEventListener('change', () => updateScanner(range.value));
    range.addEventListener('focus', () => stage.classList.add('is-focused'));
    range.addEventListener('blur', () => stage.classList.remove('is-focused'));
    range.addEventListener('pointerdown', () => stage.classList.add('is-dragging'));
    const endDrag = () => stage.classList.remove('is-dragging');
    range.addEventListener('pointerup', endDrag);
    range.addEventListener('pointercancel', endDrag);
    range.addEventListener('keydown', (e) => {
      const cur = Number(range.value) || 50;
      const step = e.shiftKey ? 10 : 5;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
        e.preventDefault();
        updateScanner(cur - step);
      } else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
        e.preventDefault();
        updateScanner(cur + step);
      } else if (e.key === 'Home') {
        e.preventDefault();
        updateScanner(0);
      } else if (e.key === 'End') {
        e.preventDefault();
        updateScanner(100);
      }
    });
    const resync = () => updateScanner(range.value || 50);
    window.addEventListener('orientationchange', () => setTimeout(resync, 120), { passive: true });
    window.addEventListener('resize', resync, { passive: true });
    $$('[data-scan-preset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (currentQcView !== 'slider') setQcView('slider');
        updateScanner(Number(btn.dataset.scanPreset));
        range.focus({ preventScroll: true });
      });
    });
  }

  function bindAuthForms() {
    // 顶部登录/注册入口 & API Key 配置入口
    $('#btnOpenAuthSheet')?.addEventListener('click', () => openAuthSheet('login'));
    $('#btnCloseAuthSheet')?.addEventListener('click', closeAuthSheet);
    $('#authSheetModal')?.addEventListener('click', (e) => {
      if (e.target?.id === 'authSheetModal') closeAuthSheet();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !$('#authSheetModal')?.classList.contains('hidden')) {
        closeAuthSheet();
      }
    });
    window.addEventListener('pf:open-auth', (e) => {
      openAuthSheet(e.detail?.mode || 'login');
    });

    $('#btnLandingApiConfig')?.addEventListener('click', () => {
      if (!isWeb() || S.user) {
        openSettingsModal?.();
      } else {
        openAuthSheet('login');
        setAuthErr('请先登录账号，登录后即可加密配置个人 API Key (BYOK)。');
      }
    });

    // 首屏编辑器预览大纲点击切换
    $$('[data-hero-sec]').forEach((btn) => {
      btn.addEventListener('click', () => renderHeroPreview(btn.dataset.heroSec));
    });

    // 五阶段流程交互预览与移动端手风琴
    renderPipelinePreview('plan', false);
    $$('#landingPipelineList .relay-step').forEach((li) => {
      li.addEventListener('click', () => renderPipelinePreview(li.dataset.stage, true));
      li.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          renderPipelinePreview(li.dataset.stage, true);
        }
      });
    });

    $('#btnHeroPrimary')?.addEventListener('click', () => {
      if ($('#btnHeroPrimary')?.dataset.directEnter === '1') {
        closeAuthSheet();
        showAppShell();
        return;
      }
      openAuthSheet('login');
    });

    $('#btnHeroResume')?.addEventListener('click', async () => {
      const pid = $('#btnHeroResume')?.dataset.projId;
      closeAuthSheet();
      showAppShell();
      if (pid && loadProject) await loadProject(pid);
    });

    $('#btnEnterWorkspace')?.addEventListener('click', () => {
      closeAuthSheet();
      showAppShell();
    });

    $('#btnLandingNext')?.addEventListener('click', () => {
      const target = $('#btnLandingNext')?.dataset.jumpStage || '';
      if (target === '__login__') {
        openAuthSheet('login');
        return;
      }
      closeAuthSheet();
      showAppShell();
      if (target) switchTab(target);
    });

    $('#authTabLogin')?.addEventListener('click', () => switchAuthTab('login'));
    $('#authTabRegister')?.addEventListener('click', () => switchAuthTab('register'));
    $('#btnForgotPwd')?.addEventListener('click', () => {
      if (!$('#rstEmail').value.trim()) $('#rstEmail').value = $('#loginEmail').value.trim();
      switchAuthTab('reset');
      setTimeout(() => $('#rstEmail')?.focus({ preventScroll: true }), 80);
    });
    $('#btnBackToLogin')?.addEventListener('click', () => switchAuthTab('login'));

    $$('#authCard input').forEach((inp) => {
      inp.addEventListener('input', () => inp.removeAttribute('aria-invalid'));
    });

    $('#authLoginForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setAuthErr('');
      const email = $('#loginEmail').value.trim();
      const password = $('#loginPassword').value;
      if (!email) { setAuthErr('请输入登录邮箱地址', 'loginEmail'); return; }
      if (!password) { setAuthErr('请输入登录密码', 'loginPassword'); return; }
      const btn = $('#btnDoLogin');
      setBtnLoading(btn, true, '登录中…');
      try {
        await api('/api/v1/auth/login', { method: 'POST', body: { email, password } });
        closeAuthSheet();
        await bootWorkspace();
        toast('登录成功');
      } catch (err) {
        setAuthErr(err.message);
      } finally {
        setBtnLoading(btn, false);
      }
    });

    $('#btnSendCode')?.addEventListener('click', async () => {
      setAuthErr('');
      const email = $('#regEmail').value.trim();
      if (!email) { setAuthErr('请先填写注册邮箱地址', 'regEmail'); return; }
      const btn = $('#btnSendCode');
      btn.disabled = true;
      btn.textContent = '发送中…';
      try {
        await api('/api/v1/auth/send-code', { method: 'POST', body: { email, purpose: 'register' } });
        toast('验证码已发送，请查收邮箱');
        startCodeCooldown(btn, 'codeTimer');
      } catch (err) {
        btn.disabled = false;
        btn.textContent = '发送验证码';
        setAuthErr(err.message, 'regEmail');
      }
    });

    $('#authRegisterForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setAuthErr('');
      const email = $('#regEmail').value.trim();
      const code = $('#regCode').value.trim();
      const password = $('#regPassword').value;
      const needCode = !$('#regCodeRow')?.classList.contains('hidden');
      if (!email) { setAuthErr('请填写注册邮箱地址', 'regEmail'); return; }
      if (needCode && code.length < 4) { setAuthErr('请输入 6 位邮箱验证码', 'regCode'); return; }
      if (password.length < 8) { setAuthErr('密码长度至少需要 8 位', 'regPassword'); return; }
      const btn = $('#btnDoRegister');
      setBtnLoading(btn, true, '正在注册…');
      try {
        await api('/api/v1/auth/register', {
          method: 'POST',
          body: { email, username: $('#regUsername').value.trim(), email_code: code, password },
        });
        closeAuthSheet();
        await bootWorkspace();
        toast('注册成功，已自动发放新用户额度');
      } catch (err) {
        setAuthErr(err.message);
      } finally {
        setBtnLoading(btn, false);
      }
    });

    $('#btnSendResetCode')?.addEventListener('click', async () => {
      setAuthErr('');
      const email = $('#rstEmail').value.trim();
      if (!email) { setAuthErr('请先填写注册邮箱地址', 'rstEmail'); return; }
      const btn = $('#btnSendResetCode');
      btn.disabled = true;
      btn.textContent = '发送中…';
      try {
        await api('/api/v1/auth/send-code', { method: 'POST', body: { email, purpose: 'reset_password' } });
        toast('如果邮箱已注册，重置验证码已发送');
        startCodeCooldown(btn, 'resetCodeTimer');
      } catch (err) {
        btn.disabled = false;
        btn.textContent = '发送验证码';
        setAuthErr(err.message, 'rstEmail');
      }
    });

    $('#authResetForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setAuthErr('');
      const email = $('#rstEmail').value.trim();
      const code = $('#rstCode').value.trim();
      const newPassword = $('#rstNewPassword').value;
      if (!email) { setAuthErr('请输入注册邮箱地址', 'rstEmail'); return; }
      if (code.length < 4) { setAuthErr('请输入收到的重置验证码', 'rstCode'); return; }
      if (newPassword.length < 8) { setAuthErr('新密码长度至少需要 8 位', 'rstNewPassword'); return; }
      const btn = $('#btnDoResetPwd');
      setBtnLoading(btn, true, '正在重置…');
      try {
        await api('/api/v1/auth/reset-password', {
          method: 'POST',
          body: { email, email_code: code, new_password: newPassword },
        });
        toast('密码已重置，请使用新密码登录');
        $('#loginEmail').value = email;
        $('#loginPassword').value = '';
        switchAuthTab('login');
        setTimeout(() => $('#loginPassword')?.focus({ preventScroll: true }), 80);
      } catch (err) {
        setAuthErr(err.message);
      } finally {
        setBtnLoading(btn, false);
      }
    });

    bindScannerControls();
  }

  return { syncLandingState, bindAuthForms, updateScanner, openAuthSheet, closeAuthSheet };
}
