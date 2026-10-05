import { h, icon } from './dom.js';

let host;

export function toast(message, { type = 'success', action, timeout = 3800 } = {}) {
  if (!host) {
    host = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' });
    document.body.append(host);
  }
  const el = h(
    'div',
    { class: `toast ${type}` },
    icon(type === 'error' || type === 'warning' ? 'alert' : 'checkCircle'),
    h('span', { text: message }),
    action ? h('button', { type: 'button', text: action.label, onclick: () => { action.onClick(); el.remove(); } }) : null,
  );
  host.append(el);
  setTimeout(() => el.remove(), type === 'error' ? timeout + 2500 : timeout);
}
