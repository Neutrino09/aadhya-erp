// Form builder for dialogs: labelled fields, required checks, inline errors.
import { combobox } from './combobox.js';
import { h } from './dom.js';

let seq = 0;

/**
 * fields: [{ key, label, type: text|textarea|number|select|combo|date|datalist, required, options,
 *            placeholder, hint, span, min, step, readonly, maxlength, section, value, onChange }]
 * Keys starting with "extra." are collected into values.extra.
 */
export function buildForm(fields, values = {}) {
  const controls = {};
  const errors = {};
  const grid = h('div', { class: 'form-grid' });

  const valueFor = (key) =>
    key.startsWith('extra.') ? (values.extra || {})[key.slice(6)] : values[key];

  for (const f of fields) {
    if (f.section) {
      grid.append(h('div', { class: 'form-section', text: f.section }));
      continue;
    }
    const id = `f-${++seq}`;
    const initial = f.value !== undefined ? f.value : valueFor(f.key);
    let control;
    let input;
    if (f.type === 'textarea') {
      input = control = h('textarea', { class: 'textarea', id, placeholder: f.placeholder, maxlength: f.maxlength, readonly: f.readonly });
      input.value = initial ?? '';
    } else if (f.type === 'select') {
      input = control = h(
        'select',
        { class: 'select', id, disabled: f.readonly },
        f.placeholder !== undefined ? h('option', { value: '', text: f.placeholder }) : null,
        (f.options || []).map((o) => {
          const opt = typeof o === 'string' ? { value: o, label: o } : o;
          return h('option', { value: opt.value, text: opt.label });
        }),
      );
      if (initial !== undefined && initial !== null) input.value = String(initial);
    } else if (f.type === 'combo') {
      const cb = combobox({ options: f.options || [], value: initial ?? null, placeholder: f.placeholder, id, onChange: f.onChange });
      control = cb.el;
      input = cb;
    } else if (f.type === 'datalist') {
      const listId = `${id}-list`;
      input = h('input', { class: 'input', id, list: listId, placeholder: f.placeholder, maxlength: f.maxlength, autocomplete: 'off' });
      input.value = initial ?? '';
      control = h('div', {}, input, h('datalist', { id: listId }, (f.options || []).map((o) => h('option', { value: o }))));
    } else {
      input = control = h('input', {
        class: 'input',
        id,
        type: f.type === 'number' ? 'number' : f.type === 'date' ? 'date' : 'text',
        placeholder: f.placeholder,
        min: f.min,
        step: f.step ?? (f.type === 'number' ? 'any' : undefined),
        maxlength: f.maxlength,
        readonly: f.readonly,
        inputmode: f.type === 'number' ? 'decimal' : undefined,
      });
      input.value = initial ?? '';
    }
    if (f.onInput && input.addEventListener) input.addEventListener('input', () => f.onInput(read(f)));
    if (f.onChange && f.type !== 'combo' && input.addEventListener) input.addEventListener('change', () => f.onChange(read(f)));
    const errorEl = h('div', { class: 'field-error', hidden: true });
    errors[f.key] = errorEl;
    controls[f.key] = { f, input };
    grid.append(
      h(
        'div',
        { class: `field ${f.span === 2 ? 'span-2' : ''}`.trim() },
        h('label', { class: 'field-label', for: id }, f.label, f.required ? h('span', { class: 'req', text: '*' }) : null),
        control,
        f.hint ? h('div', { class: 'field-hint', text: f.hint }) : null,
        errorEl,
      ),
    );
  }

  function read(f) {
    const { input } = controls[f.key];
    if (f.type === 'combo') return input.value;
    const raw = input.value;
    if (f.type === 'number') return raw === '' ? null : Number(raw);
    return typeof raw === 'string' ? raw.trim() : raw;
  }

  function setError(key, message) {
    const el = errors[key];
    if (!el) return;
    el.textContent = message || '';
    el.hidden = !message;
    const input = controls[key].input;
    const target = input.input || input;
    if (target.classList) target.classList.toggle('invalid', Boolean(message));
  }

  return {
    el: grid,
    controls,
    get(key) { return read(controls[key].f); },
    set(key, value) {
      const { f, input } = controls[key];
      if (f.type === 'combo') input.value = value;
      else input.value = value ?? '';
    },
    values() {
      const out = { extra: {} };
      for (const { f } of Object.values(controls)) {
        const v = read(f);
        if (f.key.startsWith('extra.')) out.extra[f.key.slice(6)] = v === null ? '' : v;
        else out[f.key] = v;
      }
      return out;
    },
    validate() {
      let ok = true;
      let firstBad = null;
      for (const { f } of Object.values(controls)) {
        const v = read(f);
        let msg = '';
        if (f.required && (v === null || v === '' || v === undefined)) msg = `${f.label} is required`;
        else if (f.type === 'number' && v !== null && Number.isNaN(v)) msg = `${f.label} must be a number`;
        else if (f.type === 'number' && v !== null && f.min !== undefined && v < Number(f.min)) msg = `${f.label} can't be below ${f.min}`;
        else if (f.validate) msg = f.validate(v) || '';
        setError(f.key, msg);
        if (msg && ok) { ok = false; firstBad = f.key; }
      }
      if (firstBad) {
        const input = controls[firstBad].input;
        (input.input || input).focus();
      }
      return ok;
    },
    setError,
    clearErrors() { Object.keys(errors).forEach((k) => setError(k, '')); },
  };
}

/** Custom column definitions -> form field specs. */
export function extraFields(defs) {
  if (!defs.length) return [];
  return [
    { section: 'Additional fields' },
    ...defs.map((d) => ({
      key: `extra.${d.key}`,
      label: d.label,
      type: d.type === 'number' ? 'number' : d.type === 'date' ? 'date' : 'text',
    })),
  ];
}
