/* 文枢 v2.6.1 — 模型与 BYOK 设置、积分账单、兑换码、PAT 令牌、模板与管理端模块 */
export function createAccountAdminModule(ctx) {
  const {
    S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb, fillSelect,
    uiConfirm, uiPrompt, loadConfig, refreshMe, loadMeta, copyText
  } = ctx;

  const PROVIDER_PRESETS = {
    deepseek: { label: 'DeepSeek', url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', format: 'auto' },
    qwen: { label: '通义千问', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', format: 'auto' },
    siliconflow: { label: '硅基流动', url: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3', format: 'auto' },
    moonshot: { label: 'Moonshot', url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', format: 'auto' },
    openai: { label: 'OpenAI', url: 'https://api.openai.com/v1', model: 'gpt-4.1', format: 'responses' },
    ollama: { label: '本地 Ollama', url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b', format: 'auto' },
  };
  let _providerBound = false;

  function normalizeUiApiFormat(val) {
    const s = String(val || '').trim().toLowerCase();
    if (s === 'responses' || s === 'chat_completions') return s;
    return 'auto';
  }

  function detectProvider(baseUrl) {
    const clean = String(baseUrl || '').trim().replace(/\/+$/, '').toLowerCase()
      .replace(/\/responses$/, '')
      .replace(/\/chat\/completions$/, '');
    if (!clean) return 'deepseek';
    for (const [key, p] of Object.entries(PROVIDER_PRESETS)) {
      if (clean === p.url.replace(/\/+$/, '').toLowerCase()) return key;
    }
    return 'custom';
  }

  function syncSettingsStatusBanner(hasKey, isVerified = false) {
    const pill = $('#cfgConnStatePill');
    const where = $('#cfgStorageWhereText');
    const web = isWeb();
    if (pill) {
      if (isVerified) {
        pill.className = 'pill pill-ok';
        pill.textContent = '✓ 已连接';
      } else if (hasKey || $('#cfgApiKey')?.value.trim()) {
        pill.className = 'pill pill-warn';
        pill.textContent = '已填写 · 待测';
      } else {
        pill.className = 'pill pill-muted';
        pill.textContent = '未配置';
      }
    }
    if (where) {
      if (web) {
        where.textContent = '密钥经 Fernet 强加密保存在您的云端账户中，仅在发起请求时于服务端内存解密调用。';
      } else if ($('#cfgSessionOnly')?.checked) {
        where.textContent = '当前已开启「仅本次会话有效」：密钥仅驻留服务内存，不写入磁盘文件。';
      } else {
        where.textContent = '密钥经本机密钥加密保存在本地 config.json，数据不出本机。';
      }
    }
  }

  function setActiveProviderChip(key) {
    $$('#cfgProviderBar .provider-chip').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.provider === key);
    });
  }

  function bindProviderControls() {
    if (_providerBound) return;
    _providerBound = true;
    const presetModels = new Set(Object.values(PROVIDER_PRESETS).map((p) => p.model));
    $$('#cfgProviderBar .provider-chip').forEach((btn) => {
      btn.addEventListener('click', () => {
        const key = btn.dataset.provider;
        setActiveProviderChip(key);
        const testBtn = $('#btnTestLlm');
        testBtn?.classList.remove('is-verified');
        if (testBtn && !testBtn.disabled) testBtn.textContent = '测试连接';
        if ($('#llmTestResult')) $('#llmTestResult').textContent = '';
        if (key === 'custom') {
          const fold = $('#cfgAdvancedFold');
          if (fold) fold.open = true;
          setTimeout(() => $('#cfgBaseUrl')?.focus({ preventScroll: true }), 40);
          return;
        }
        const preset = PROVIDER_PRESETS[key];
        if (!preset) return;
        $('#cfgBaseUrl').value = preset.url;
        if ($('#cfgApiFormat')) $('#cfgApiFormat').value = preset.format || 'auto';
        const curModel = ($('#cfgModel').value || '').trim();
        if (!curModel || presetModels.has(curModel)) $('#cfgModel').value = preset.model;
        syncSettingsStatusBanner(!!(S.config?.has_api_key || S.llmConfig?.has_api_key), false);
      });
    });
    $('#cfgApiFormat')?.addEventListener('change', () => {
      const testBtn = $('#btnTestLlm');
      testBtn?.classList.remove('is-verified');
      if (testBtn && !testBtn.disabled) testBtn.textContent = '测试连接';
      if ($('#llmTestResult')) $('#llmTestResult').textContent = '';
      syncSettingsStatusBanner(!!(S.config?.has_api_key || S.llmConfig?.has_api_key), false);
    });
    $('#cfgSessionOnly')?.addEventListener('change', () => {
      syncSettingsStatusBanner(!!S.config?.has_api_key, false);
    });
    $('#cfgApiKey')?.addEventListener('input', () => {
      const testBtn = $('#btnTestLlm');
      testBtn?.classList.remove('is-verified');
      if (testBtn && !testBtn.disabled) testBtn.textContent = '测试连接';
      syncSettingsStatusBanner(!!(S.config?.has_api_key || S.llmConfig?.has_api_key), false);
    });
  }

  /* ================================================================ Modals: Settings, Credits, PAT & Admin */
  async function openSettingsModal() {
    bindProviderControls();
    const web = isWeb();
    $('#webByokBanner').classList.toggle('hidden', !web);
    $('#localOnlyTimeout').classList.toggle('hidden', web);
    $('#localOnlyConcurrency').classList.toggle('hidden', web);
    $('#localSourcesCard').classList.toggle('hidden', web);
    $('#providerOllamaBtn')?.classList.toggle('hidden', web);
    $('#localSessionKeyWrap')?.classList.toggle('hidden', web);
    $('#changePwdBox')?.classList.toggle('hidden', !web);
    const testBtn = $('#btnTestLlm');
    if (testBtn) {
      testBtn.classList.remove('is-verified', 'is-loading');
      testBtn.textContent = '测试连接';
    }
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
      const fmtVal = normalizeUiApiFormat(c.api_format || c.llm_api_format);
      if ($('#cfgApiFormat')) $('#cfgApiFormat').value = fmtVal;
      const sm = c.stage_models || {};
      $('#cfgMPlan').value = sm.plan || '';
      $('#cfgMLit').value = sm.literature || '';
      $('#cfgMWrite').value = sm.write || '';
      $('#cfgMReview').value = sm.review || '';
      $('#cfgMEdit').value = sm.edit || '';
      const pk = detectProvider(c.base_url);
      setActiveProviderChip(pk);
      const hasStageOverride = Object.values(sm).some((v) => String(v || '').trim().length > 0);
      if ($('#cfgAdvancedFold')) $('#cfgAdvancedFold').open = (pk === 'custom' || hasStageOverride);
      const curSig = `byok|${(c.base_url || '').trim()}|${(c.llm_model || 'deepseek-chat').trim()}|${fmtVal}|${c.has_api_key ? '1' : '0'}`;
      syncSettingsStatusBanner(!!c.has_api_key, !!(S.llmVerifiedSig && S.llmVerifiedSig === curSig));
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
    const fmtVal = normalizeUiApiFormat(c.llm_api_format);
    if ($('#cfgApiFormat')) $('#cfgApiFormat').value = fmtVal;
    $('#cfgTimeout').value = c.llm_timeout || 120;
    $('#cfgConcurrency').value = c.llm_max_concurrency || 3;
    const sm = c.stage_models || {};
    $('#cfgMPlan').value = sm.plan || '';
    $('#cfgMLit').value = sm.literature || '';
    $('#cfgMWrite').value = sm.write || '';
    $('#cfgMReview').value = sm.review || '';
    $('#cfgMEdit').value = sm.edit || '';
    const pk = detectProvider(c.llm_base_url);
    setActiveProviderChip(pk);
    const hasStageOverride = Object.values(sm).some((v) => String(v || '').trim().length > 0);
    if ($('#cfgAdvancedFold')) $('#cfgAdvancedFold').open = (pk === 'custom' || hasStageOverride);
    const curSig = `${c.effective_mode || 'local'}|${(c.llm_base_url || '').trim()}|${(c.llm_model || 'deepseek-chat').trim()}|${fmtVal}|${c.has_api_key ? '1' : '0'}`;
    syncSettingsStatusBanner(!!c.has_api_key, !!(S.llmVerifiedSig && S.llmVerifiedSig === curSig));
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

  async function testLlmConnection(e) {
    const btn = e?.currentTarget || $('#btnTestLlm');
    const out = $('#llmTestResult');
    if (btn) {
      btn.disabled = true;
      btn.classList.remove('is-verified');
      btn.classList.add('is-loading');
      btn.textContent = '测试中…';
    }
    if (out) out.textContent = '正在探测连通性…';
    try {
      const res = await api('/api/v1/me/llm-test', {
        method: 'POST',
        body: {
          use_byok: isWeb() ? $('#cfgUseByok').checked : true,
          base_url: $('#cfgBaseUrl').value.trim(),
          api_key: $('#cfgApiKey').value.trim(),
          llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
          api_format: normalizeUiApiFormat($('#cfgApiFormat')?.value),
        },
      });
      const feeNote = (isWeb() && res.credits_charged > 0)
        ? ` · 消耗 ${res.credits_charged} 积分（剩余 ${res.credit_balance ?? S.user?.credit_balance ?? 0}）`
        : '';
      const fmtLabel = res.api_format === 'responses' ? 'Responses · ' : (res.api_format === 'chat_completions' ? 'Chat · ' : '');
      if (out) out.textContent = `✓ 连通正常（${fmtLabel}${res.model} · ${res.latency_ms}ms${feeNote}）`;
      if (btn) {
        btn.classList.add('is-verified');
        btn.textContent = '✓ 已连接';
      }
      const effMode = isWeb() ? ($('#cfgUseByok').checked ? 'byok' : 'platform') : (S.config?.effective_mode || 'local');
      const hasKey = !!($('#cfgApiKey').value.trim() || S.config?.has_api_key || S.llmConfig?.has_api_key);
      const effFmt = normalizeUiApiFormat($('#cfgApiFormat')?.value);
      S.llmVerifiedSig = `${effMode}|${$('#cfgBaseUrl').value.trim()}|${$('#cfgModel').value.trim() || 'deepseek-chat'}|${effFmt}|${hasKey ? '1' : '0'}`;
      syncSettingsStatusBanner(hasKey, true);
      if (isWeb()) await refreshMe().catch(() => {});
      loadConfig().catch(() => {});
      toast(`模型接口连通测试通过${feeNote}`);
    } catch (err) {
      S.llmVerifiedSig = '';
      if (out) out.textContent = `未连通：${err.message}`;
      if (btn) {
        btn.classList.remove('is-verified');
        btn.textContent = '重试连接';
      }
      syncSettingsStatusBanner(!!(S.config?.has_api_key || S.llmConfig?.has_api_key), false);
      loadConfig().catch(() => {});
      toast(err.message, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('is-loading');
      }
    }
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
          api_format: normalizeUiApiFormat($('#cfgApiFormat')?.value),
          stage_models: stageModels,
        };
        await api('/api/v1/me/llm-config', { method: 'PUT', body });
        S.llmVerifiedSig = '';
        await Promise.all([loadConfig(), refreshMe()]);
        closeModal('modalSettings');
        toast('个人模型设置已加密保存');
        return;
      }

      const patch = {
        llm_base_url: $('#cfgBaseUrl').value.trim(),
        llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
        llm_api_format: normalizeUiApiFormat($('#cfgApiFormat')?.value),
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
      if ($('#cfgSessionOnly')?.checked) patch.session_only = true;
      await api('/api/v1/config', { method: 'POST', body: patch });
      S.llmVerifiedSig = '';
      await loadConfig();
      closeModal('modalSettings');
      toast(patch.session_only ? '配置已保存（密钥仅本次会话有效，未写入磁盘）' : '配置已保存（密钥已本机加密落盘）');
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
        $('#creditLedgerWrap').innerHTML = `<div class="table-wrap"><table class="data-table">
          <thead><tr><th>时间</th><th>说明</th><th>模型</th><th>Tokens</th><th>变动</th><th>结余</th></tr></thead>
          <tbody>${rows.map((r) => {
            const tokStr = (r.prompt_tokens || r.completion_tokens)
              ? `${r.prompt_tokens || 0}/${r.completion_tokens || 0}`
              : '-';
            return `<tr>
            <td>${esc(new Date(r.created_at * 1000).toLocaleString())}</td>
            <td>${esc(r.reason || '')}</td>
            <td>${esc(r.model || '-')}</td>
            <td>${esc(tokStr)}</td>
            <td style="color:${r.delta > 0 ? '#16a34a' : (r.delta < 0 ? '#dc2626' : 'var(--muted)')}"><strong>${r.delta >= 0 ? '+' : ''}${r.delta}</strong></td>
            <td>${r.balance_after}</td>
          </tr>`;
          }).join('')}</tbody>
        </table></div>`;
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
        if (!nextActive && !(await uiConfirm('确定禁用该用户？禁用后将立即踢下线并吊销其 API 令牌。', { title: '禁用用户确认', okText: '确认禁用' }))) return;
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
        const raw = await uiPrompt('请输入调整积分数（正数增加，负数扣减）：', '10000', { title: '自定义调整额度', okText: '确认调整', inputType: 'number' });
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



  return { openSettingsModal, saveSettings, testLlmConnection, openCreditsModal, openTokensModal, refreshTokensList, loadAdminOverview, loadAdminUsers, loadAdminRedeemCodes, openAdminModal, openTemplatesModal, refreshTemplatesList };
}
