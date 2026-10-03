import { h, icon } from './dom.js';

/** Standard page frame: header (crumbs, title, subtitle, actions) + body. */
export function pageFrame(root, { crumbs, title, subtitle, actions = [] }) {
  const sub = h('p', { class: 'page-sub' }, subtitle || '');
  const head = h(
    'header',
    { class: 'page-head' },
    h(
      'div',
      { class: 'page-head-row' },
      h('div', {}, crumbs ? h('div', { class: 'crumbs', text: crumbs }) : null, h('h1', { class: 'page-title', text: title }), sub),
      h('div', { class: 'page-actions' }, actions),
    ),
  );
  const body = h('div', { class: 'page-body' });
  root.replaceChildren(head, body);
  return { head, body, setSubtitle: (text) => { sub.textContent = text; } };
}

export function searchBox(placeholder, onInput) {
  const input = h('input', { class: 'input', type: 'search', placeholder, 'aria-label': placeholder });
  input.addEventListener('input', () => onInput(input.value));
  return { el: h('div', { class: 'search' }, icon('search'), input), input };
}

export function selectBox(options, { label, value, onChange }) {
  const sel = h(
    'select',
    { class: 'select', 'aria-label': label },
    options.map((o) => (typeof o === 'string' ? h('option', { value: o, text: o }) : h('option', { value: o.value, text: o.label }))),
  );
  if (value !== undefined) sel.value = value;
  sel.addEventListener('change', () => onChange(sel.value));
  return sel;
}

export function card({ title, subtitle, actions = [], body, flush = false }) {
  return h(
    'section',
    { class: 'card' },
    title || actions.length
      ? h(
          'div',
          { class: 'card-head' },
          h('div', {}, title ? h('h2', { class: 'card-title', text: title }) : null, subtitle ? h('div', { class: 'card-sub', text: subtitle }) : null),
          h('div', { class: 'spacer' }),
          actions,
        )
      : null,
    flush ? body : h('div', { class: 'card-body' }, body),
  );
}

/** Listen for data changes while a page is open; returns an unsubscribe function. */
export function onDataChanged(handler) {
  const fn = (e) => handler(e.detail?.entity);
  document.addEventListener('aadhya:changed', fn);
  return () => document.removeEventListener('aadhya:changed', fn);
}
