/* 文枢 v2.6.1 — 模型与 BYOK 设置、积分账单、兑换码、PAT 令牌、模板与管理端模块 */
export function createAccountAdminModule(ctx) {
  const {
    S, $, $$, esc, U, api, toast, openModal, closeModal, isWeb, fillSelect,
    uiConfirm, uiPrompt, loadConfig, getLlmConfigSig, refreshMe, loadMeta, copyText
  } = ctx;

  const PROVIDER_PRESETS = {
    deepseek: { label: 'DeepSeek', url: 'https://api.deepseek.com/v1', model: 'deepseek-chat', format: 'chat_completions' },
    zhipu: { label: '智谱 GLM', url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-plus', format: 'chat_completions' },
    qwen: { label: '通义千问', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus', format: 'chat_completions' },
    siliconflow: { label: '硅基流动', url: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3', format: 'chat_completions' },
    openrouter: { label: 'OpenRouter', url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4.1-mini', format: 'chat_completions' },
    moonshot: { label: 'Moonshot', url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k', format: 'chat_completions' },
    openai: { label: 'OpenAI', url: 'https://api.openai.com/v1', model: 'gpt-4.1', format: 'responses' },
    ollama: { label: '本地 Ollama', url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:14b', format: 'chat_completions' },
  };
  const STAGE_META = [
    { key: 'plan', modelId: '#cfgMPlan' },
    { key: 'literature', modelId: '#cfgMLit' },
    { key: 'write', modelId: '#cfgMWrite' },
    { key: 'review', modelId: '#cfgMReview' },
    { key: 'edit', modelId: '#cfgMEdit' },
  ];
  let _providerBound = false;
  const _stageSavedKeys = {};

  function syncStageCardBadge(stage) {
    const meta = STAGE_META.find((m) => m.key === stage);
    if (!meta) return;
    const badge = $(`#cfgStageBadge_${stage}`);
    if (!badge) return;
    const url = ($(`#cfgStageUrl_${stage}`)?.value || '').trim();
    const typedKey = ($(`#cfgStageKey_${stage}`)?.value || '').trim();
    const cleared = !!$(`#cfgStageClearKey_${stage}`)?.checked;
    const hasKey = !!typedKey || (!cleared && !!_stageSavedKeys[stage]);
    const fmt = ($(`#cfgStageFmt_${stage}`)?.value || '').trim();
    const model = ($(meta.modelId)?.value || '').trim();
    if (url || hasKey || fmt) {
      badge.className = 'pill pill-ok stage-cfg-badge';
      badge.textContent = hasKey ? '独立通道 · 已配密钥' : '独立通道';
    } else if (model) {
      badge.className = 'pill pill-warn stage-cfg-badge';
      badge.textContent = '仅改模型';
    } else {
      badge.className = 'pill pill-muted stage-cfg-badge';
      badge.textContent = '继承主通道';
    }
  }

  function populateStageConfigs(stageConfigs, stageModels) {
    const scMap = stageConfigs || {};
    const smMap = stageModels || {};
    let anyEndpoint = false;
    STAGE_META.forEach(({ key, modelId }) => {
      const item = scMap[key] || {};
      const modelVal = item.model || smMap[key] || '';
      const urlVal = item.base_url || '';
      const fmtVal = item.api_format || '';
      const hasKey = !!item.has_api_key;
      _stageSavedKeys[key] = hasKey;
      if ($(modelId)) $(modelId).value = modelVal;
      if ($(`#cfgStageUrl_${key}`)) $(`#cfgStageUrl_${key}`).value = urlVal;
      if ($(`#cfgStageKey_${key}`)) {
        $(`#cfgStageKey_${key}`).value = '';
        $(`#cfgStageKey_${key}`).placeholder = hasKey
          ? '已保存独立密钥（留空保留）'
          : '留空继承同源主密钥或保留已存密钥';
      }
      if ($(`#cfgStageFmt_${key}`)) $(`#cfgStageFmt_${key}`).value = fmtVal;
      if ($(`#cfgStageClearKey_${key}`)) $(`#cfgStageClearKey_${key}`).checked = false;
      if ($(`#cfgStageProv_${key}`)) $(`#cfgStageProv_${key}`).value = '';
      if ($(`#cfgStageTestRes_${key}`)) $(`#cfgStageTestRes_${key}`).textContent = '';
      const hasOwn = !!(urlVal || hasKey || fmtVal);
      if ($(`#cfgStageFold_${key}`)) $(`#cfgStageFold_${key}`).open = hasOwn;
      if (hasOwn) anyEndpoint = true;
      syncStageCardBadge(key);
    });
    return anyEndpoint;
  }

  function collectStagePayloads() {
    const stageModels = {};
    const stageConfigs = {};
    STAGE_META.forEach(({ key, modelId }) => {
      const model = ($(modelId)?.value || '').trim();
      stageModels[key] = model;
      stageConfigs[key] = {
        base_url: ($(`#cfgStageUrl_${key}`)?.value || '').trim(),
        api_key: ($(`#cfgStageKey_${key}`)?.value || '').trim(),
        clear_api_key: !!$(`#cfgStageClearKey_${key}`)?.checked,
        model,
        api_format: ($(`#cfgStageFmt_${key}`)?.value || '').trim(),
      };
    });
    return { stageModels, stageConfigs };
  }

  async function testStageConnection(stage, btn) {
    const meta = STAGE_META.find((m) => m.key === stage);
    const out = $(`#cfgStageTestRes_${stage}`);
    const fold = $(`#cfgStageFold_${stage}`);
    if (fold && !fold.open) fold.open = true;
    if (btn) {
      btn.disabled = true;
      btn.textContent = '测…';
    }
    if (out) out.textContent = '探测中…';
    try {
      const res = await api('/api/v1/me/llm-test', {
        method: 'POST',
        body: {
          stage,
          use_byok: isWeb() ? $('#cfgUseByok').checked : true,
          use_form_config: true,
          base_url: ($(`#cfgStageUrl_${stage}`)?.value || '').trim(),
          api_key: ($(`#cfgStageKey_${stage}`)?.value || '').trim(),
          clear_api_key: !!$(`#cfgStageClearKey_${stage}`)?.checked,
          llm_model: ($(meta?.modelId)?.value || '').trim(),
          api_format: ($(`#cfgStageFmt_${stage}`)?.value || '').trim(),
          primary_base_url: $('#cfgBaseUrl')?.value.trim() || '',
          primary_api_key: $('#cfgApiKey')?.value.trim() || '',
          primary_clear_api_key: !!$('#cfgClearKey')?.checked,
          primary_model: $('#cfgModel')?.value.trim() || '',
          primary_api_format: normalizeUiApiFormat($('#cfgApiFormat')?.value),
        },
      });
      const fmtLabel = res.api_format === 'responses' ? 'Responses · ' : (res.api_format === 'chat_completions' ? 'Chat · ' : '');
      const feeNote = (isWeb() && res.credits_charged > 0) ? ` · 扣 ${res.credits_charged} 积分` : '';
      if (out) out.textContent = `✓ 已连通（${fmtLabel}${res.model} · ${res.latency_ms}ms${feeNote}）`;
      toast(`阶段 ${stage} 连通测试通过`);
    } catch (err) {
      if (out) out.textContent = `未连通：${err.message}`;
      toast(`阶段 ${stage}：${err.message}`, true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = '测试';
      }
    }
  }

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

  function syncTestButtonsForMode() {
    const blocked = isWeb() && !$('#cfgUseByok')?.checked && S.user?.role !== 'admin';
    const testBtn = $('#btnTestLlm');
    if (testBtn) {
      testBtn.disabled = blocked;
      testBtn.title = blocked ? '开启 BYOK 并填写自有接口后可测试连通性' : '测试连接';
    }
    $$('button[data-test-stage]').forEach((b) => { b.disabled = blocked; });
    const out = $('#llmTestResult');
    if (blocked && out && !out.textContent.trim()) {
      out.textContent = '开启 BYOK 后可测试自有接口连通性';
    } else if (!blocked && out && out.textContent === '开启 BYOK 后可测试自有接口连通性') {
      out.textContent = '';
    }
  }

  function bindProviderControls() {
    if (_providerBound) return;
    _providerBound = true;
    $('#cfgUseByok')?.addEventListener('change', () => syncTestButtonsForMode());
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
    STAGE_META.forEach(({ key, modelId }) => {
      $(`#cfgStageProv_${key}`)?.addEventListener('change', (e) => {
        const preset = PROVIDER_PRESETS[e.target.value];
        if (!preset) return;
        if ($(`#cfgStageUrl_${key}`)) $(`#cfgStageUrl_${key}`).value = preset.url;
        if ($(`#cfgStageFmt_${key}`)) $(`#cfgStageFmt_${key}`).value = preset.format || 'auto';
        const modelEl = $(modelId);
        if (modelEl && !modelEl.value.trim()) modelEl.value = preset.model;
        if ($(`#cfgStageTestRes_${key}`)) $(`#cfgStageTestRes_${key}`).textContent = '';
        syncStageCardBadge(key);
      });
      [modelId, `#cfgStageUrl_${key}`, `#cfgStageKey_${key}`, `#cfgStageFmt_${key}`, `#cfgStageClearKey_${key}`].forEach((sel) => {
        const el = $(sel);
        if (!el) return;
        const ev = el.type === 'checkbox' || el.tagName === 'SELECT' ? 'change' : 'input';
        el.addEventListener(ev, () => {
          if ($(`#cfgStageTestRes_${key}`)) $(`#cfgStageTestRes_${key}`).textContent = '';
          syncStageCardBadge(key);
        });
      });
    });
    $$('button[data-test-stage]').forEach((btn) => {
      btn.addEventListener('click', () => testStageConnection(btn.dataset.testStage, btn));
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
    $$('.stage-prov-ollama').forEach((opt) => { opt.hidden = web; opt.disabled = web; });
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
        ? `未开启 BYOK 时将使用平台内置智能引擎（${c.platform_model || '文枢智能引擎'}）并按实际用量扣减积分。`
        : '平台当前未配置默认模型，请开启 BYOK 并填写您自己的 HTTPS API 接口与密钥。';
      $('#cfgBaseUrl').value = c.base_url || '';
      $('#cfgApiKey').value = '';
      $('#cfgApiKey').placeholder = c.has_api_key ? '已加密保存（留空保留）' : 'sk-...';
      $('#cfgClearKey').checked = false;
      $('#cfgModel').value = c.byok_model || '';
      const fmtVal = normalizeUiApiFormat(c.api_format || c.llm_api_format);
      if ($('#cfgApiFormat')) $('#cfgApiFormat').value = fmtVal;
      const sm = c.stage_models || {};
      const hasStageEndpoint = populateStageConfigs(c.stage_configs, sm);
      const pk = detectProvider(c.base_url);
      setActiveProviderChip(pk);
      const hasStageOverride = Object.values(sm).some((v) => String(v || '').trim().length > 0);
      if ($('#cfgAdvancedFold')) $('#cfgAdvancedFold').open = (pk === 'custom' || hasStageOverride || hasStageEndpoint);
      const curSig = getLlmConfigSig({
        effective_mode: 'byok',
        llm_base_url: c.base_url || '',
        llm_model: c.byok_model || 'deepseek-chat',
        llm_api_format: fmtVal,
        has_api_key: !!c.has_api_key,
      });
      syncSettingsStatusBanner(!!c.has_api_key, !!(S.llmVerifiedSig && S.llmVerifiedSig === curSig));
      syncTestButtonsForMode();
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
    const hasStageEndpoint = populateStageConfigs(c.stage_configs, sm);
    const pk = detectProvider(c.llm_base_url);
    setActiveProviderChip(pk);
    const hasStageOverride = Object.values(sm).some((v) => String(v || '').trim().length > 0);
    if ($('#cfgAdvancedFold')) $('#cfgAdvancedFold').open = (pk === 'custom' || hasStageOverride || hasStageEndpoint);
    const curSig = getLlmConfigSig(c);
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
    syncTestButtonsForMode();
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
          use_form_config: true,
          base_url: $('#cfgBaseUrl').value.trim(),
          api_key: $('#cfgApiKey').value.trim(),
          clear_api_key: !!$('#cfgClearKey')?.checked,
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
      const effMode = isWeb() ? ($('#cfgUseByok').checked ? 'byok' : 'platform') : 'local';
      const effUrl = $('#cfgBaseUrl').value.trim();
      const effModel = $('#cfgModel').value.trim() || 'deepseek-chat';
      const effFmt = normalizeUiApiFormat($('#cfgApiFormat')?.value);
      const hasKey = effMode === 'platform'
        ? true
        : !!($('#cfgApiKey').value.trim() || S.config?.has_api_key || S.llmConfig?.has_api_key);
      const verifiedSig = getLlmConfigSig({
        effective_mode: effMode,
        llm_base_url: effUrl,
        llm_model: effModel,
        llm_api_format: effFmt,
        has_api_key: hasKey,
      });
      S.llmVerifiedSig = verifiedSig;
      syncSettingsStatusBanner(hasKey, true);
      if (isWeb()) await refreshMe().catch(() => {});
      await loadConfig().catch(() => {});
      // Re-apply verified signature in case loadConfig() saw unsaved previous config on disk
      S.llmVerifiedSig = verifiedSig;
      const badge = $('#llmBadge');
      if (badge) {
        const modeLbl = effMode === 'byok' ? 'BYOK' : (isWeb() ? '平台模型' : '内置智能体');
        badge.className = 'badge ok topbar-badge';
        badge.textContent = `${modeLbl} · 已连通 · ${effModel}`;
      }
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
      const { stageModels, stageConfigs } = collectStagePayloads();
      if (isWeb()) {
        const body = {
          use_byok: $('#cfgUseByok').checked,
          base_url: $('#cfgBaseUrl').value.trim(),
          api_key: $('#cfgApiKey').value.trim(),
          clear_api_key: $('#cfgClearKey').checked,
          llm_model: $('#cfgModel').value.trim() || 'deepseek-chat',
          api_format: normalizeUiApiFormat($('#cfgApiFormat')?.value),
          stage_models: stageModels,
          stage_configs: stageConfigs,
        };
        const prevSig = S.llmVerifiedSig;
        const savedWeb = await api('/api/v1/me/llm-config', { method: 'PUT', body });
        const nextSig = getLlmConfigSig(savedWeb);
        S.llmVerifiedSig = (prevSig && prevSig === nextSig) ? prevSig : '';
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
        stage_configs: stageConfigs,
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
      const prevSig = S.llmVerifiedSig;
      const savedLocal = await api('/api/v1/config', { method: 'POST', body: patch });
      const nextSig = getLlmConfigSig({
        ...savedLocal,
        llm_api_format: savedLocal.llm_api_format || patch.llm_api_format,
      });
      S.llmVerifiedSig = (prevSig && prevSig === nextSig) ? prevSig : '';
      await loadConfig();
      closeModal('modalSettings');
      toast(patch.session_only ? '配置已保存（密钥仅本次会话有效，未写入磁盘）' : '配置已保存（密钥已本机加密落盘）');
    } catch (e) { toast(e.message, true); }
  }

  async function openCreditsModal() {
    try {
      await refreshMe();
      const rows = await api('/api/v1/me/credits/ledger?limit=100');
      const bal = Number(S.user?.credit_balance ?? 0);
      const estPapers = bal > 0 ? Math.floor(bal / 5500) : 0;
      $('#creditSummaryBox').innerHTML = `当前余额：<strong>${bal} 积分</strong> · 账户：${esc(S.user?.email || '')}<div class="muted" style="font-size:12px;margin-top:4px">${bal >= 5500 ? `按 8,000 字标准全流程均值测算，约可完成 <strong>${estPapers}</strong> 篇完整初稿（开启 BYOK 自有密钥不扣积分）。` : '余额偏低：可先使用兑换码充值，或开启 BYOK 自有密钥免积分运行。'}</div>`;
      const estBox = $('#creditEstimateBox');
      if (estBox) {
        estBox.innerHTML = `<div style="font-size:12.5px;font-weight:600;margin-bottom:6px">常见篇幅全流程参考消耗（规划 + 文献 + 写作 + 审稿 + 统合）</div>
          <div class="table-wrap"><table class="data-table">
            <thead><tr><th>论文类型 / 篇幅</th><th>参考总 Token</th><th>参考积分区间</th><th>说明</th></tr></thead>
            <tbody>
              <tr><td>文献综述 / 设计方案（约 3,000 字）</td><td>1.2 万 – 2.5 万</td><td>1,500 – 3,200</td><td>含一次审稿与统合</td></tr>
              <tr><td>课程论文（约 5,000 字）</td><td>2.0 万 – 4.0 万</td><td>2,400 – 4,800</td><td>按标准倍率估算</td></tr>
              <tr><td>本科毕业论文（8,000 – 10,000 字）</td><td>3.0 万 – 6.5 万</td><td>3,500 – 8,000</td><td>含分片并发与重排</td></tr>
              <tr><td>硕士学位论文（约 20,000 字）</td><td>7.5 万 – 15 万</td><td>8,500 – 18,000</td><td>建议分章节按需执行</td></tr>
            </tbody>
          </table></div>
          <div class="muted" style="font-size:11.5px;margin-top:6px">实际扣费按上游模型真实返回的 prompt / completion tokens 与后台倍率结算；开启 BYOK 自有 Key 不消耗平台积分。</div>`;
      }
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

  let _admPlatformBound = false;

  async function loadAdminPlatformLlm() {
    if (!$('#admPlatformLlmCard')) return;
    const pill = $('#admPlatStatusPill');
    let d;
    try {
      d = await api('/api/v1/admin/platform-llm');
    } catch (err) {
      if (pill) {
        pill.className = 'pill pill-err';
        pill.textContent = '加载失败';
      }
      if ($('#admPlatTestRes')) $('#admPlatTestRes').textContent = `读取配置失败：${err.message}`;
      return;
    }
    if (pill) {
      pill.className = d.ready ? 'pill pill-ok' : 'pill pill-warn';
      pill.textContent = d.ready ? (d.has_override ? '已在线接管 · 就绪' : 'ENV 默认 · 就绪') : '未就绪';
    }
    if ($('#admPlatAlias')) $('#admPlatAlias').value = d.alias || '文枢智能引擎';
    if ($('#admPlatModel')) $('#admPlatModel').value = d.llm_model || '';
    if ($('#admPlatUrl')) $('#admPlatUrl').value = d.base_url || '';
    if ($('#admPlatKey')) {
      $('#admPlatKey').value = '';
      $('#admPlatKey').placeholder = d.has_api_key ? '已加密保存（留空保留）' : 'sk-...';
    }
    if ($('#admPlatClearKey')) $('#admPlatClearKey').checked = false;
    if ($('#admPlatFmt')) $('#admPlatFmt').value = normalizeUiApiFormat(d.api_format);
    if ($('#admPlatTimeout')) $('#admPlatTimeout').value = d.llm_timeout || 120;
    if ($('#admPlatConcurrency')) $('#admPlatConcurrency').value = d.llm_max_concurrency || 3;
    if ($('#admPlatTestRes')) $('#admPlatTestRes').textContent = '';

    const sc = d.stage_configs || {};
    let anyStageCustom = false;
    STAGE_META.forEach(({ key }) => {
      const it = sc[key] || {};
      if ($(`#admStModel_${key}`)) $(`#admStModel_${key}`).value = it.model || '';
      if ($(`#admStFmt_${key}`)) $(`#admStFmt_${key}`).value = it.api_format || '';
      if ($(`#admStUrl_${key}`)) $(`#admStUrl_${key}`).value = it.base_url || '';
      if ($(`#admStKey_${key}`)) {
        $(`#admStKey_${key}`).value = '';
        $(`#admStKey_${key}`).placeholder = it.has_api_key ? '已加密保存（留空保留）' : '留空继承同源或保留已存';
      }
      if ($(`#admStClear_${key}`)) $(`#admStClear_${key}`).checked = false;
      if ($(`#admStTestRes_${key}`)) $(`#admStTestRes_${key}`).textContent = '';
      if (it.model || it.base_url || it.has_api_key || it.api_format) anyStageCustom = true;
    });
    if ($('#admPlatStagesFold')) $('#admPlatStagesFold').open = anyStageCustom;
    if ($('#admPlatPricingJson')) {
      $('#admPlatPricingJson').value = JSON.stringify(d.model_pricing || {}, null, 2);
    }
  }

  function bindAdminPlatformControls() {
    if (_admPlatformBound) return;
    _admPlatformBound = true;
    $('#btnAdmTestPlatform')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      const out = $('#admPlatTestRes');
      btn.disabled = true;
      if (out) out.textContent = '探测中…';
      try {
        const res = await api('/api/v1/admin/platform-llm/test', {
          method: 'POST',
          body: {
            use_form_config: true,
            base_url: $('#admPlatUrl')?.value.trim() || '',
            api_key: $('#admPlatKey')?.value.trim() || '',
            clear_api_key: !!$('#admPlatClearKey')?.checked,
            llm_model: $('#admPlatModel')?.value.trim() || '',
            api_format: $('#admPlatFmt')?.value || '',
          },
        });
        const fmtLbl = res.api_format === 'responses' ? 'Responses · ' : (res.api_format === 'chat_completions' ? 'Chat · ' : '');
        if (out) out.textContent = `✓ 已连通（${fmtLbl}${res.model} · ${res.latency_ms}ms）`;
        toast('平台主通道连通正常');
      } catch (err) {
        if (out) out.textContent = `未连通：${err.message}`;
        toast(err.message, true);
      } finally { btn.disabled = false; }
    });
    $$('button[data-adm-test-stage]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const stage = btn.dataset.admTestStage;
        const out = $(`#admStTestRes_${stage}`);
        btn.disabled = true;
        if (out) out.textContent = '探测中…';
        try {
          const res = await api('/api/v1/admin/platform-llm/test', {
            method: 'POST',
            body: {
              stage,
              use_form_config: true,
              base_url: $(`#admStUrl_${stage}`)?.value.trim() || '',
              api_key: $(`#admStKey_${stage}`)?.value.trim() || '',
              clear_api_key: !!$(`#admStClear_${stage}`)?.checked,
              llm_model: $(`#admStModel_${stage}`)?.value.trim() || '',
              api_format: $(`#admStFmt_${stage}`)?.value || '',
              primary_base_url: $('#admPlatUrl')?.value.trim() || '',
              primary_api_key: $('#admPlatKey')?.value.trim() || '',
              primary_clear_api_key: !!$('#admPlatClearKey')?.checked,
              primary_model: $('#admPlatModel')?.value.trim() || '',
              primary_api_format: $('#admPlatFmt')?.value || '',
            },
          });
          const fmtLbl = res.api_format === 'responses' ? 'Responses · ' : (res.api_format === 'chat_completions' ? 'Chat · ' : '');
          if (out) out.textContent = `✓ 已连通（${fmtLbl}${res.model} · ${res.latency_ms}ms）`;
          toast(`平台阶段 ${stage} 连通正常`);
        } catch (err) {
          if (out) out.textContent = `未连通：${err.message}`;
          toast(err.message, true);
        } finally { btn.disabled = false; }
      });
    });
    $('#btnSaveAdminPlatform')?.addEventListener('click', async () => {
      let modelPricing = null;
      const rawPricing = ($('#admPlatPricingJson')?.value || '').trim();
      if (rawPricing) {
        try {
          modelPricing = JSON.parse(rawPricing);
        } catch {
          toast('模型积分倍率 JSON 格式不正确', true);
          return;
        }
      }
      const stageConfigs = {};
      STAGE_META.forEach(({ key }) => {
        stageConfigs[key] = {
          base_url: $(`#admStUrl_${key}`)?.value.trim() || '',
          api_key: $(`#admStKey_${key}`)?.value.trim() || '',
          clear_api_key: !!$(`#admStClear_${key}`)?.checked,
          model: $(`#admStModel_${key}`)?.value.trim() || '',
          api_format: $(`#admStFmt_${key}`)?.value || '',
        };
      });
      try {
        await api('/api/v1/admin/platform-llm', {
          method: 'PUT',
          body: {
            alias: $('#admPlatAlias')?.value.trim() || '文枢智能引擎',
            base_url: $('#admPlatUrl')?.value.trim() || '',
            api_key: $('#admPlatKey')?.value.trim() || '',
            clear_api_key: !!$('#admPlatClearKey')?.checked,
            llm_model: $('#admPlatModel')?.value.trim() || 'deepseek-chat',
            api_format: normalizeUiApiFormat($('#admPlatFmt')?.value),
            llm_timeout: Number($('#admPlatTimeout')?.value) || 120,
            llm_max_concurrency: Number($('#admPlatConcurrency')?.value) || 3,
            stage_configs: stageConfigs,
            ...(modelPricing !== null ? { model_pricing: modelPricing } : {}),
          },
        });
        await Promise.all([loadAdminOverview(), loadAdminPlatformLlm(), loadConfig()]);
        toast('平台引擎配置已加密保存并立即生效');
      } catch (err) { toast(err.message, true); }
    });
  }

  async function openAdminModal() {
    bindAdminPlatformControls();
    try {
      await Promise.all([loadAdminOverview(), loadAdminPlatformLlm(), loadAdminUsers(''), loadAdminRedeemCodes()]);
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
    const pe = st.platform_engine;
    let peBox = $('#adminPlatformEngineBox');
    if (pe && $('#adminStatsGrid')) {
      if (!peBox) {
        peBox = document.createElement('div');
        peBox.id = 'adminPlatformEngineBox';
        peBox.className = 'sub-card';
        peBox.style.marginTop = '10px';
        $('#adminStatsGrid').insertAdjacentElement('afterend', peBox);
      }
      const stParts = Object.entries(pe.stages || {}).map(([k, v]) => {
        const tag = v.independent ? `${v.model}@独立通道` : v.model;
        return `<span class="pill ${v.ready ? 'pill-ok' : 'pill-muted'}">${esc(k)}: ${esc(tag || '未配')}</span>`;
      }).join(' ');
      peBox.innerHTML = `<div style="font-size:12.5px;display:flex;flex-wrap:wrap;gap:8px;align-items:center">
        <strong>🔒 平台引擎（仅管理员可见）</strong>
        <span class="muted">对外别名：${esc(pe.alias || '文枢智能引擎')}</span>
        <span class="muted">主模型：<code>${esc(pe.primary_model || '未配')}</code> (${esc(pe.api_format || 'auto')})</span>
        ${pe.primary_host ? `<span class="muted">主域：<code>${esc(pe.primary_host)}</code></span>` : ''}
      </div>
      <div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px">${stParts}</div>`;
    }
    const cfg = st.settings || {};
    $('#admInitCredits').value = cfg.initial_user_credits ?? 50000;
    $('#admMinCredits').value = cfg.min_start_credits ?? 500;
    if ($('#admRunRateLimit')) $('#admRunRateLimit').value = cfg.llm_run_rate_limit_per_hour ?? 12;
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
