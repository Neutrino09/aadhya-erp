// Searchable select: type a code or name, pick with mouse or arrow keys + Enter.
import { h } from './dom.js';

let seq = 0;

/**
 * combobox({ options: [{ value, code, label, meta, disabled }], value, placeholder, onChange, required })
 * Returns { el, input, get value(), set value(v), setOptions(list) }.
 */
export function combobox({ options = [], value = null, placeholder = 'Search…', onChange, id, invalidClass = 'invalid' } = {}) {
  const listId = `cb-${++seq}`;
  let items = options;
  let selected = items.find((o) => o.value === value) || null;
  let active = -1;
  let shown = [];

  const input = h('input', {
    class: 'input',
    type: 'text',
    id,
    placeholder,
    autocomplete: 'off',
    role: 'combobox',
    'aria-autocomplete': 'list',
    'aria-expanded': 'false',
    'aria-controls': listId,
  });
  const list = h('ul', { class: 'combo-list', id: listId, role: 'listbox', hidden: true });
  const el = h('div', { class: 'combo' }, input, list);

  const text = (o) => (o ? (o.code ? `${o.code} — ${o.label}` : o.label) : '');
  input.value = text(selected);

  function render() {
    const q = input.value.trim().toLowerCase();
    const exact = selected && input.value === text(selected);
    shown = items.filter((o) => exact || !q || `${o.code || ''} ${o.label} ${o.meta || ''}`.toLowerCase().includes(q)).slice(0, 80);
    list.replaceChildren(
      ...(shown.length
        ? shown.map((o, i) =>
            h(
              'li',
              {
                role: 'option',
                'aria-selected': String(i === active),
                'aria-disabled': o.disabled ? 'true' : null,
                style: o.disabled ? { opacity: 0.5 } : null,
                onpointerdown: (e) => { e.preventDefault(); pick(o); },
              },
              o.code ? h('span', { class: 'code', text: o.code }) : null,
              h('span', { text: o.label }),
              o.meta ? h('span', { class: 'meta', text: o.meta }) : null,
            ),
          )
        : [h('li', { class: 'none', text: 'No matches' })]),
    );
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }

  function hide() {
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    active = -1;
  }

  function pick(o) {
    if (!o || o.disabled) return;
    selected = o;
    input.value = text(o);
    input.classList.remove(invalidClass);
    hide();
    if (onChange) onChange(o.value, o);
  }

  input.addEventListener('focus', () => { input.select(); render(); });
  input.addEventListener('input', () => { active = 0; render(); });
  input.addEventListener('blur', () => {
    setTimeout(hide, 120);
    if (selected && input.value !== text(selected)) {
      if (!input.value.trim()) {
        selected = null;
        if (onChange) onChange(null, null);
      } else input.value = text(selected);
    }
  });
  input.addEventListener('keydown', (e) => {
    if (list.hidden && (e.key === 'ArrowDown' || e.key === 'Enter')) { render(); return; }
    if (e.key === 'ArrowDown') { active = Math.min(active + 1, shown.length - 1); render(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { active = Math.max(active - 1, 0); render(); e.preventDefault(); }
    else if (e.key === 'Enter') { if (shown[active]) { pick(shown[active]); e.preventDefault(); } }
    else if (e.key === 'Escape') { if (!list.hidden) { hide(); e.stopPropagation(); } }
  });

  return {
    el,
    input,
    get value() { return selected ? selected.value : null; },
    set value(v) { selected = items.find((o) => o.value === v) || null; input.value = text(selected); },
    get option() { return selected; },
    setOptions(next) { items = next; if (selected) selected = items.find((o) => o.value === selected.value) || null; },
  };
}
