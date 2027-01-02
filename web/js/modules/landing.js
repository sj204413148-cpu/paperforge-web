/* 文枢 v2.6.6 — 首页主入口、认证表单校验、启动失败重试与五阶段进度同步模块 */
export function createLandingModule(ctx) {
  const {
    S, $, $$, api, toast, isWeb, showAppShell, bootWorkspace, switchTab, openModal, closeModal,
  } = ctx;

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  const CODE_RE = /^\d{6}$/;

  let _bootRetryTimer = null;
  let _bootRetryCount = 0;
  let _bootRetryHandler = null;
  let _bootOnlineListener = null;

  function clearBootTimers() {
    if (_bootRetryTimer) {
      clearInterval(_bootRetryTimer);
      _bootRetryTimer = null;
    }
    if (_bootOnlineListener) {
      window.removeEventListener('online', _bootOnlineListener);
      _bootOnlineListener = null;
    }
  }

  function hideBootError() {
    clearBootTimers();
    _bootRetryCount = 0;
    $('#bootErrorView')?.classList.add('hidden');
  }

  function showBootError(err, onRetry) {
    clearBootTimers();
    _bootRetryHandler = onRetry;
    $('#authView')?.classList.add('hidden');
    $('#appLayout')?.classList.add('hidden');
    const view = $('#bootErrorView');
    if (!view) return;
    view.classList.remove('hidden');

    const msgEl = $('#bootErrorMsg');
    const raw = String(err?.message || '').trim();
    const isNet = /failed to fetch|networkerror|load failed|timeout|aborted/i.test(raw);
    if (msgEl) {
      msgEl.textContent = isNet
        ? '当前网络波动或服务暂不可达，请检查网络连接后重试。'
        : (raw ? `初始化异常：${raw}` : '未能获取服务初始化状态，请稍后重试。');
    }

    const retryBtn = $('#btnBootRetry');
    const reloadBtn = $('#btnBootReload');
    if (retryBtn && !retryBtn.dataset.bound) {
      retryBtn.dataset.bound = '1';
      retryBtn.addEventListener('click', () => {
        clearBootTimers();
        if (_bootRetryHandler) _bootRetryHandler();
      });
    }
    if (reloadBtn && !reloadBtn.dataset.bound) {
      reloadBtn.dataset.bound = '1';
      reloadBtn.addEventListener('click', () => window.location.reload());
    }

    const cdEl = $('#bootRetryCountdown');
    if (_bootRetryCount < 3) {
      _bootRetryCount += 1;
      let remain = _bootRetryCount === 1 ? 8 : 15;
      if (cdEl) cdEl.textContent = `将在 ${remain} 秒后自动重试（第 ${_bootRetryCount}/3 次）…`;
      _bootRetryTimer = setInterval(() => {
        remain -= 1;
        if (remain <= 0) {
          clearBootTimers();
          if (cdEl) cdEl.textContent = '正在自动重试连接…';
          if (_bootRetryHandler) _bootRetryHandler();
        } else if (cdEl) {
          cdEl.textContent = `将在 ${remain} 秒后自动重试（第 ${_bootRetryCount}/3 次）…`;
        }
      }, 1000);
    } else if (cdEl) {
      cdEl.textContent = '已自动重试 3 次，请检查网络后点击「立即重试」。';
    }

    _bootOnlineListener = () => {
      clearBootTimers();
      if (cdEl) cdEl.textContent = '检测到网络已恢复，正在重连…';
      if (_bootRetryHandler) _bootRetryHandler();
    };
    window.addEventListener('online', _bootOnlineListener);
  }

  const STAGE_META = [
    { key: 'plan', label: '选题与大纲规划' },
    { key: 'literature', label: '真实文献检索' },
    { key: 'write', label: '并发分片写作' },
    { key: 'review', label: '审稿与机器质检' },
    { key: 'edit', label: '统合返修与导出' },
  ];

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

  function syncLandingState(previewOnly = false) {
    const canEnterDirect = previewOnly || !isWeb() || !!S.user;
    const primaryBtn = $('#btnHeroPrimary');
    const statusText = $('#heroEntryStatusText');
    const statusBox = $('#heroEntryStatus');

    if (primaryBtn) {
      primaryBtn.dataset.directEnter = canEnterDirect ? '1' : '0';
      primaryBtn.textContent = canEnterDirect ? '进入工作台 →' : '立即开始写作 →';
    }
    if (statusBox && statusText) {
      statusBox.classList.toggle('is-ready', canEnterDirect);
      if (!isWeb()) {
        statusText.textContent = '当前状态：本地单机模式已就绪，免登录即可直接进入工作台；右侧为对外 Web 端账号预览。';
      } else if (S.user) {
        statusText.textContent = `当前状态：已登录（${S.user.email || S.user.username}），可直接返回工作台继续写作。`;
      } else {
        statusText.textContent = '当前状态：Web 公网模式，请登录或注册后进入工作台（支持平台额度与 BYOK）。';
      }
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
      nextBtn.textContent = '前往登录 ↑';
      nextBtn.dataset.jumpStage = '__login__';
    }
  }

  let _sampleData = null;

  function renderSampleTab(tab) {
    const body = $('#samplePreviewBody');
    if (!body || !_sampleData) return;
    $$('#samplePreviewTabs .sample-tab').forEach((b) => b.classList.toggle('active', b.dataset.stab === tab));
    const escFn = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\x22/g, '&quot;');
    if (tab === 'refs') {
      const refs = _sampleData.references || [];
      const refItems = refs.map((r) => '<li><div>' + escFn(r.formatted || r.title) + '</div><div class="muted" style="font-size:11.5px;margin-top:2px">DOI: <code>' + escFn(r.doi || '无') + '</code></div></li>').join('');
      body.innerHTML = '<ol class="sample-ref-list">' + refItems + '</ol>';
    } else if (tab === 'quality') {
      const q = _sampleData.quality || {};
      const st = q.stats || {};
      const issues = q.issues || [];
      const issueItems = issues.map((i) => '<li><strong>[' + escFn(i.type || '检查') + ']</strong> ' + escFn(i.message || '') + '</li>').join('');
      const issueHtml = issues.length
        ? '<ul class="arch-list">' + issueItems + '</ul>'
        : '<p class="muted" style="margin:0">未发现越界引文、断流残稿或术语混写问题，已满足导出条件。</p>';
      body.innerHTML = '<div class="metrics-grid" style="margin-bottom:10px">'
        + '<div class="stat-tile"><div class="lbl">正文总字数</div><div class="val">' + String(st.total_chars ?? '-') + '</div></div>'
        + '<div class="stat-tile"><div class="lbl">已选文献</div><div class="val">' + String(st.selected_refs ?? (_sampleData.references || []).length) + '</div></div>'
        + '<div class="stat-tile"><div class="lbl">越界引文</div><div class="val">' + String((st.out_of_range || []).length) + '</div></div>'
        + '<div class="stat-tile"><div class="lbl">质检结论</div><div class="val">' + (q.ok === false ? '待修' : '通过') + '</div></div>'
        + '</div>' + issueHtml;
    } else {
      const p = _sampleData.project || {};
      const secs = _sampleData.sections || [];
      const U = window.WenshuUtils || {};
      const proseHtml = secs.map((s) => {
        const inner = U.renderPaperPreview ? U.renderPaperPreview(s.content || '', 'sample') : escFn(s.content || '').replace(/\n/g, '<br>');
        return '<h4>' + escFn(s.heading) + '</h4><div class="sample-sec-body">' + inner + '</div>';
      }).join('');
      body.innerHTML = '<div class="sample-paper-head"><h3>' + escFn(p.title) + '</h3>'
        + '<div class="muted" style="font-size:12px">' + escFn(p.doc_type) + ' · ' + escFn(p.degree) + ' · 模板：' + escFn(p.school_template) + '</div>'
        + '<p class="sample-abs"><strong>摘要：</strong>' + escFn(p.abstract_zh) + '</p>'
        + '<div class="muted" style="font-size:12px"><strong>关键词：</strong>' + escFn(p.keywords_zh) + '</div></div>'
        + '<div class="sample-paper-prose">' + proseHtml + '</div>';
    }
  }

  async function openSamplePreviewModal() {
    openModal?.('modalSamplePreview');
    const body = $('#samplePreviewBody');
    if (!_sampleData) {
      if (body) body.innerHTML = '<div class="empty-hint">正在载入免登录示例论文与质检报告…</div>';
      try {
        _sampleData = await api('/api/v1/sample/preview');
      } catch (err) {
        if (body) body.innerHTML = `<div class="empty-hint">载入示例失败：${String(err.message || '')}</div>`;
        return;
      }
    }
    renderSampleTab('paper');
  }

  function bindAuthForms() {
    $('#btnHeroPrimary')?.addEventListener('click', () => {
      if ($('#btnHeroPrimary')?.dataset.directEnter === '1') {
        showAppShell();
        return;
      }
      switchAuthTab('login');
      $('#authCard')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setTimeout(() => $('#loginEmail')?.focus({ preventScroll: true }), 260);
    });

    $('#btnLandingNext')?.addEventListener('click', () => {
      const target = $('#btnLandingNext')?.dataset.jumpStage || '';
      if (target === '__login__') {
        switchAuthTab('login');
        $('#authCard')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setTimeout(() => $('#loginEmail')?.focus({ preventScroll: true }), 260);
        return;
      }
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

    $('#btnOpenArchModal')?.addEventListener('click', () => openModal?.('modalArchInfo'));
    $('#btnOpenSampleModal')?.addEventListener('click', openSamplePreviewModal);
    $('#btnOpenSampleCard')?.addEventListener('click', openSamplePreviewModal);
    $$('#samplePreviewTabs .sample-tab').forEach((btn) => {
      btn.addEventListener('click', () => renderSampleTab(btn.dataset.stab || 'paper'));
    });
    $('#btnSampleGoRegister')?.addEventListener('click', () => {
      closeModal?.('modalSamplePreview');
      switchAuthTab('register');
      $('#authCard')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setTimeout(() => $('#regEmail')?.focus({ preventScroll: true }), 260);
    });
    $('#btnMobileJumpAuth')?.addEventListener('click', () => {
      switchAuthTab('login');
      $('#authCard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      setTimeout(() => $('#loginEmail')?.focus({ preventScroll: true }), 260);
    });
    $('#btnArchGoAuth')?.addEventListener('click', () => {
      closeModal?.('modalArchInfo');
      switchAuthTab('login');
      $('#authCard')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setTimeout(() => $('#loginEmail')?.focus({ preventScroll: true }), 260);
    });

    $('#authLoginForm')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setAuthErr('');
      const email = $('#loginEmail').value.trim();
      const password = $('#loginPassword').value;
      if (!email) { setAuthErr('请输入登录邮箱地址', 'loginEmail'); return; }
      if (!EMAIL_RE.test(email)) { setAuthErr('请输入有效的邮箱地址（如 name@example.com）', 'loginEmail'); return; }
      if (!password) { setAuthErr('请输入登录密码', 'loginPassword'); return; }
      const btn = $('#btnDoLogin');
      setBtnLoading(btn, true, '登录中…');
      try {
        await api('/api/v1/auth/login', { method: 'POST', body: { email, password } });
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
      if (!EMAIL_RE.test(email)) { setAuthErr('请输入有效的邮箱地址（如 name@example.com）', 'regEmail'); return; }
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
      if (!EMAIL_RE.test(email)) { setAuthErr('请输入有效的邮箱地址（如 name@example.com）', 'regEmail'); return; }
      if (needCode && !CODE_RE.test(code)) { setAuthErr('请输入 6 位纯数字邮箱验证码', 'regCode'); return; }
      if (password.length < 8) { setAuthErr('密码长度至少需要 8 位', 'regPassword'); return; }
      const btn = $('#btnDoRegister');
      setBtnLoading(btn, true, '正在注册…');
      try {
        await api('/api/v1/auth/register', {
          method: 'POST',
          body: { email, username: $('#regUsername').value.trim(), email_code: code, password },
        });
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
      if (!EMAIL_RE.test(email)) { setAuthErr('请输入有效的邮箱地址（如 name@example.com）', 'rstEmail'); return; }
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
      if (!EMAIL_RE.test(email)) { setAuthErr('请输入有效的邮箱地址（如 name@example.com）', 'rstEmail'); return; }
      if (!CODE_RE.test(code)) { setAuthErr('请输入 6 位纯数字重置验证码', 'rstCode'); return; }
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
  }

  return { syncLandingState, bindAuthForms, showBootError, hideBootError };
}
