// Modal dialogs and confirmations.
import { button, h, iconButton } from './dom.js';

const stack = [];

function trapFocus(event, dialog) {
  if (event.key !== 'Tab') return;
  const focusable = [...dialog.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
    .filter((el) => !el.disabled && el.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    last.focus();
    event.preventDefault();
  } else if (!event.shiftKey && document.activeElement === last) {
    first.focus();
    event.preventDefault();
  }
}

/**
 * openDialog({ title, subtitle, size: ''|'wide'|'xwide'|'xxwide', body: Node, actions: Node[], left: Node, onClose })
 * Returns { close, body, foot, setBusy }.
 */
export function openDialog({ title, subtitle, size = '', body, actions = [], left, onClose, closeOnEscape = true }) {
  const previous = document.activeElement;
  const titleId = `dlg-${Math.random().toString(36).slice(2, 8)}`;
  const bodyEl = h('div', { class: 'dialog-body' }, body);
  const footEl = h('div', { class: 'dialog-foot' }, left ? h('div', { class: 'left' }, left) : null, actions);
  let busy = false;
  const dialog = h(
    'div',
    { class: `dialog ${size}`.trim(), role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
    h(
      'div',
      { class: 'dialog-head' },
      h('div', {}, h('h2', { class: 'dialog-title', id: titleId, text: title }), subtitle ? h('div', { class: 'dialog-sub', text: subtitle }) : null),
      h('div', { class: 'spacer' }),
      iconButton('close', 'Close', () => close()),
    ),
    bodyEl,
    actions.length || left ? footEl : null,
  );
  const overlay = h('div', { class: 'overlay' }, dialog);

  function onKey(event) {
    if (stack[stack.length - 1] !== api) return;
    if (event.key === 'Escape' && closeOnEscape && !busy) {
      event.preventDefault();
      close();
    }
    trapFocus(event, dialog);
  }

  function close(result) {
    if (!overlay.isConnected) return;
    overlay.remove();
    document.removeEventListener('keydown', onKey, true);
    stack.splice(stack.indexOf(api), 1);
    if (previous && previous.focus) previous.focus();
    if (onClose) onClose(result);
  }

  const api = {
    close,
    body: bodyEl,
    foot: footEl,
    dialog,
    setBusy(value) {
      busy = value;
      dialog.querySelectorAll('.dialog-foot button').forEach((b) => { b.disabled = value; });
    },
  };
  stack.push(api);
  document.addEventListener('keydown', onKey, true);
  document.body.append(overlay);
  requestAnimationFrame(() => {
    const target = dialog.querySelector('[autofocus], .dialog-body input:not([readonly]), .dialog-body select, .dialog-body textarea')
      || dialog.querySelector('.dialog-foot .btn.primary');
    if (target) target.focus();
  });
  return api;
}

/** confirmDialog({ title, message, confirmLabel, tone: 'primary'|'danger' }) -> Promise<boolean> */
export function confirmDialog({ title, message, confirmLabel = 'Confirm', tone = 'primary', detail }) {
  return new Promise((resolve) => {
    let answered = false;
    const dlg = openDialog({
      title,
      body: h('div', {}, h('p', { style: { margin: 0 }, text: message }), detail || null),
      actions: [
        button('Cancel', { onClick: () => dlg.close() }),
        button(confirmLabel, {
          kind: tone === 'danger' ? 'danger primary' : 'primary',
          onClick: () => { answered = true; dlg.close(); },
        }),
      ],
      onClose: () => resolve(answered),
    });
  });
}
