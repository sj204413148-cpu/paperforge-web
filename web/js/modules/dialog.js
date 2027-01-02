/* 文枢 v2.6.6 — 统一应用内非阻塞确认/输入弹窗与完整键盘焦点陷阱管理模块 */
const FOCUSABLE_SEL = 'a[href], button:not([disabled]), input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

export function createDialogModule(ctx) {
  const { $, $$, S, closeOnboarding } = ctx;
  let _resolver = null;
  let _mode = 'confirm';
  const _openerMap = new Map();

  function hasUnsavedChanges() {
    if (S?.secDirty || S?.outlineDirty) return true;
    const pMat = $('#pMaterial');
    return !!(S?.project && pMat && pMat.value !== (S.project.material || ''));
  }

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    if (el.hidden || el.closest('.hidden')) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    return el.getClientRects().length > 0;
  }

  function getFocusable(container) {
    if (!container) return [];
    return Array.from(container.querySelectorAll(FOCUSABLE_SEL)).filter((el) => {
      if (el.closest('details:not([open])') && el.tagName !== 'SUMMARY') return false;
      return isVisible(el);
    });
  }

  function focusFirstControl(modalEl, preferEl = null) {
    if (!modalEl) return;
    const card = modalEl.querySelector('.modal-card');
    if (card && !card.hasAttribute('tabindex')) card.setAttribute('tabindex', '-1');
    setTimeout(() => {
      if (preferEl && isVisible(preferEl)) {
        preferEl.focus({ preventScroll: true });
        return;
      }
      const list = getFocusable(modalEl);
      if (list.length) list[0].focus({ preventScroll: true });
      else if (card) card.focus({ preventScroll: true });
    }, 10);
  }

  function onModalOpened(modalEl, preferEl = null) {
    if (!modalEl) return;
    const prev = document.activeElement;
    if (prev && prev !== document.body && !modalEl.contains(prev)) {
      _openerMap.set(modalEl, prev);
    }
    focusFirstControl(modalEl, preferEl);
  }

  function onModalClosed(modalEl) {
    if (!modalEl) return;
    const opener = _openerMap.get(modalEl);
    _openerMap.delete(modalEl);
    if (opener && opener.isConnected && isVisible(opener)) {
      setTimeout(() => opener.focus({ preventScroll: true }), 0);
    }
  }

  function resolve(value) {
    const res = _resolver;
    _resolver = null;
    const modal = $('#modalDialog');
    modal?.classList.add('hidden');
    $('#btnDialogSecondary')?.classList.add('hidden');
    if (modal) onModalClosed(modal);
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
    secondaryText = '',
    cancelText = '取消',
    mode = 'confirm',
    defaultValue = '',
    placeholder = '',
    inputType = 'text',
  }) {
    if (_resolver) resolve(_mode === 'prompt' ? null : (_mode === 'choice' ? 'cancel' : false));
    const modal = $('#modalDialog');
    if (!modal) {
      return Promise.resolve(mode === 'prompt' ? defaultValue : (mode === 'choice' ? 'cancel' : false));
    }
    _mode = mode;
    const isPrompt = mode === 'prompt';
    const isChoice = mode === 'choice';
    $('#dialogTitle').textContent = title || (isPrompt ? '请输入' : '操作确认');
    $('#dialogMessage').textContent = String(message || '');
    $('#btnDialogOk').textContent = okText;
    $('#btnDialogCancel').textContent = cancelText;
    const secBtn = $('#btnDialogSecondary');
    if (secBtn) {
      if (isChoice && secondaryText) {
        secBtn.textContent = secondaryText;
        secBtn.classList.remove('hidden');
      } else {
        secBtn.classList.add('hidden');
      }
    }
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
    const prev = document.activeElement;
    if (prev && prev !== document.body && !modal.contains(prev)) {
      _openerMap.set(modal, prev);
    }
    modal.classList.remove('hidden');
    const card = modal.querySelector('.modal-card');
    if (card && !card.hasAttribute('tabindex')) card.setAttribute('tabindex', '-1');
    setTimeout(() => {
      if (isPrompt) { inp.focus({ preventScroll: true }); inp.select(); }
      else $('#btnDialogOk')?.focus({ preventScroll: true });
    }, 10);
    return new Promise((res) => {
      _resolver = res;
    });
  }

  function uiConfirm(message, opts = {}) {
    return open({ ...opts, message, mode: 'confirm' });
  }

  function uiPrompt(message, defaultValue = '', opts = {}) {
    return open({ ...opts, message, defaultValue, mode: 'prompt' });
  }

  function uiChoice(message, opts = {}) {
    return open({
      ...opts,
      message,
      okText: opts.primaryText || opts.okText || '确定',
      secondaryText: opts.secondaryText || '',
      cancelText: opts.cancelText || '取消',
      mode: 'choice',
    });
  }

  function cancel() {
    resolve(_mode === 'prompt' ? null : (_mode === 'choice' ? 'cancel' : false));
  }

  function bind() {
    $('#btnDialogClose')?.addEventListener('click', cancel);
    $('#btnDialogCancel')?.addEventListener('click', cancel);
    $('#btnDialogSecondary')?.addEventListener('click', () => resolve('secondary'));
    $('#btnDialogOk')?.addEventListener('click', () => {
      resolve(_mode === 'prompt' ? $('#dialogInput').value : (_mode === 'choice' ? 'primary' : true));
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
      const openModals = $$ ? Array.from($$('.modal:not(.hidden)')) : [];
      if (e.key === 'Tab' && openModals.length) {
        const top = isOpen() ? $('#modalDialog') : openModals[openModals.length - 1];
        const items = getFocusable(top);
        if (!items.length) {
          e.preventDefault();
          const card = top.querySelector('.modal-card');
          if (card) card.focus({ preventScroll: true });
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        const active = document.activeElement;
        if (!top.contains(active)) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus({ preventScroll: true });
        } else if (e.shiftKey && active === first) {
          e.preventDefault();
          last.focus({ preventScroll: true });
        } else if (!e.shiftKey && active === last) {
          e.preventDefault();
          first.focus({ preventScroll: true });
        }
        return;
      }
      if (e.key !== 'Escape') return;
      if (isOpen()) {
        e.preventDefault();
        cancel();
        return;
      }
      if (openModals.length) {
        e.preventDefault();
        const top = openModals[openModals.length - 1];
        if (top.id === 'modalOnboarding' && closeOnboarding) {
          closeOnboarding(false);
        } else {
          top.classList.add('hidden');
          onModalClosed(top);
        }
      }
    });
    window.addEventListener('beforeunload', (e) => {
      if (!hasUnsavedChanges()) return;
      e.preventDefault();
      e.returnValue = '';
    });
  }

  return {
    uiConfirm, uiPrompt, uiChoice, cancel, isOpen, bind,
    focusFirstControl, onModalOpened, onModalClosed, hasUnsavedChanges,
  };
}
