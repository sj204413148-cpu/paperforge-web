/* 文枢 v2.6.2 — 统一应用内非阻塞确认/输入弹窗与键盘无障碍管理模块 */
export function createDialogModule(ctx) {
  const { $, $$, S, closeOnboarding } = ctx;
  let _resolver = null;
  let _mode = 'confirm';

  function hasUnsavedChanges() {
    if (S?.secDirty || S?.outlineDirty) return true;
    const pMat = $('#pMaterial');
    return !!(S?.project && pMat && pMat.value !== (S.project.material || ''));
  }

  function focusFirstControl(modalEl) {
    setTimeout(() => {
      const f = modalEl.querySelector('input:not([type="hidden"]):not([disabled]), textarea:not([disabled]), select:not([disabled]), button:not([disabled])');
      if (f) f.focus({ preventScroll: true });
    }, 10);
  }

  function resolve(value) {
    const res = _resolver;
    _resolver = null;
    $('#modalDialog')?.classList.add('hidden');
    if (res) res(value);
  }

  function isOpen() {
    const el = $('#modalDialog');
    return !!(el && !el.classList.contains('hidden'));
  }

  function open({
    title,
    message,
    okText = '确认',
    cancelText = '取消',
    isPrompt = false,
    defaultValue = '',
    placeholder = '',
    inputType = 'text',
  }) {
    if (_resolver) resolve(_mode === 'prompt' ? null : false);
    const modal = $('#modalDialog');
    if (!modal) {
      return Promise.resolve(isPrompt ? defaultValue : false);
    }
    _mode = isPrompt ? 'prompt' : 'confirm';
    $('#dialogTitle').textContent = title || (isPrompt ? '请输入' : '操作确认');
    $('#dialogMessage').textContent = String(message || '');
    $('#btnDialogOk').textContent = okText;
    $('#btnDialogCancel').textContent = cancelText;
    const inpWrap = $('#dialogInputWrap');
    const inp = $('#dialogInput');
    if (isPrompt) {
      inpWrap.classList.remove('hidden');
      inp.type = inputType || 'text';
      inp.placeholder = placeholder || '';
      inp.value = String(defaultValue ?? '');
    } else {
      inpWrap.classList.add('hidden');
    }
    modal.classList.remove('hidden');
    setTimeout(() => {
      if (isPrompt) { inp.focus(); inp.select(); }
      else $('#btnDialogOk')?.focus();
    }, 10);
    return new Promise((res) => {
      _resolver = res;
    });
  }

  function uiConfirm(message, opts = {}) {
    return open({ ...opts, message, isPrompt: false });
  }

  function uiPrompt(message, defaultValue = '', opts = {}) {
    return open({ ...opts, message, defaultValue, isPrompt: true });
  }

  function cancel() {
    resolve(_mode === 'prompt' ? null : false);
  }

  function bind() {
    $('#btnDialogClose')?.addEventListener('click', cancel);
    $('#btnDialogCancel')?.addEventListener('click', cancel);
    $('#btnDialogOk')?.addEventListener('click', () => {
      resolve(_mode === 'prompt' ? $('#dialogInput').value : true);
    });
    $('#dialogInput')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        resolve($('#dialogInput').value);
      }
    });
    $('#modalDialog')?.addEventListener('click', (e) => {
      if (e.target === e.currentTarget) cancel();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (isOpen()) {
        e.preventDefault();
        cancel();
        return;
      }
      const openModals = $$ ? $$('.modal:not(.hidden)') : [];
      if (openModals.length) {
        const top = openModals[openModals.length - 1];
        if (top.id === 'modalOnboarding' && closeOnboarding) closeOnboarding(false);
        else top.classList.add('hidden');
      }
    });
    window.addEventListener('beforeunload', (e) => {
      if (!hasUnsavedChanges()) return;
      e.preventDefault();
      e.returnValue = '';
    });
  }

  return { uiConfirm, uiPrompt, cancel, isOpen, bind, focusFirstControl, hasUnsavedChanges };
}
