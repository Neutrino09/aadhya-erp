// Tiny DOM helpers. All user data goes in as text nodes (never innerHTML).
import { ICONS } from './icons.js';

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key === 'style' && typeof value === 'object') Object.assign(el.style, value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'value' && 'value' in el) el.value = value;
    else if (value === true) el.setAttribute(key, '');
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of [children].flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

export function icon(name, cls) {
  const tpl = document.createElement('template');
  tpl.innerHTML = (ICONS[name] || ICONS.dot).trim(); // trusted, built-in SVG only
  const svg = tpl.content.firstElementChild;
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  if (cls) svg.classList.add(cls);
  return svg;
}

export function button(label, { kind = '', iconName, onClick, title, type = 'button', disabled } = {}) {
  return h(
    'button',
    { class: `btn ${kind}`.trim(), type, title, onclick: onClick, disabled },
    iconName ? icon(iconName) : null,
    label,
  );
}

export function iconButton(iconName, title, onClick) {
  return h('button', { class: 'icon-btn', type: 'button', title, 'aria-label': title, onclick: onClick }, icon(iconName));
}

export function chip(label, tone = '') {
  return h('span', { class: `chip ${tone}`.trim() }, label);
}

export function statusChip(status) {
  return chip(status, status === 'Active' ? 'ok' : '');
}

export function stockChip(status, label) {
  return chip(label || { ok: 'In stock', low: 'Low', critical: 'Critical', out: 'Out of stock' }[status], status);
}

// A part whose Part No. still starts with TMP- has a temporary code. It is changed in Part Master (Edit)
// once the real number exists; stock, history and item lines follow the new number.
export const isTempCode = (partNo) => /^TMP-/i.test(partNo || '');
export const TEMP_CODE_HINT = 'Temporary code. Change the Part No. in Part Master (Edit) once the real number exists.';

export function tempNote() {
  return h('div', { class: 'cell-sub temp-note', title: TEMP_CODE_HINT, text: 'Temporary code' });
}

export function emptyState(title, text, action) {
  return h('div', { class: 'empty' }, h('strong', { text: title }), text ? h('div', { text }) : null, action || null);
}

export function strip(kind, message, extra) {
  const iconName = { success: 'checkCircle', error: 'alert', warning: 'alert', info: 'info' }[kind];
  return h('div', { class: `strip ${kind}`, role: kind === 'error' ? 'alert' : 'status' }, icon(iconName), h('div', {}, message, extra || null));
}

export function debounce(fn, ms = 200) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}
