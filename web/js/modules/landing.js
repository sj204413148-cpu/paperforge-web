/* 文枢 v2.6.4 — 首页主入口、认证表单状态与五阶段真实进度同步模块 */
export function createLandingModule(ctx) {
  const {
    S, $, $$, api, toast, isWeb, showAppShell, bootWorkspace, switchTab,
  } = ctx;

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
        statusText.textContent = '当前状态：Web 公网模式，请在右侧登录或注册后进入工作台（支持平台额度与 BYOK）。';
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
  }

  return { syncLandingState, bindAuthForms };
}
