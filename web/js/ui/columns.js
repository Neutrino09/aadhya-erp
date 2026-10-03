// "Columns" dialog: add or hide custom columns without changing code.
import { api, notifyChanged } from '../api.js';
import { store } from '../store.js';
import { openDialog } from './dialog.js';
import { button, chip, h, strip } from './dom.js';
import { toast } from './toast.js';

const TYPES = [
  { value: 'text', label: 'Text' },
  { value: 'number', label: 'Number' },
  { value: 'date', label: 'Date' },
];

export async function openColumnsDialog(entity, title) {
  const listEl = h('div');
  const msg = h('div');
  const label = h('input', { class: 'input', placeholder: 'e.g. Drawing Number', maxlength: '80' });
  const type = h('select', { class: 'select', style: { width: '140px' } }, TYPES.map((t) => h('option', { value: t.value, text: t.label })));
  const addBtn = button('Add column', { kind: 'primary', iconName: 'plus', onClick: add });

  async function load() {
    store.invalidateFields(entity);
    const fields = await store.fields(entity, { all: true });
    listEl.replaceChildren(
      fields.length
        ? h(
            'table',
            { class: 'data' },
            h('thead', {}, h('tr', {}, h('th', { text: 'Column' }), h('th', { text: 'Type' }), h('th', { text: 'Shown' }), h('th', {}))),
            h(
              'tbody',
              {},
              fields.map((f) =>
                h(
                  'tr',
                  { class: f.active ? '' : 'dim' },
                  h('td', { class: 'cell-main', text: f.label }),
                  h('td', { text: TYPES.find((t) => t.value === f.type)?.label || f.type }),
                  h('td', {}, f.active ? chip('Shown', 'ok') : chip('Hidden')),
                  h(
                    'td',
                    { class: 'actions' },
                    button(f.active ? 'Hide' : 'Show', {
                      kind: 'small',
                      onClick: async () => {
                        await api.put(`/api/fields/${f.id}`, { active: !f.active });
                        store.invalidateFields(entity);
                        notifyChanged(entity);
                        load();
                      },
                    }),
                  ),
                ),
              ),
            ),
          )
        : h('p', { class: 'muted', text: 'No extra columns yet.' }),
    );
  }

  async function add() {
    msg.replaceChildren();
    if (!label.value.trim()) {
      msg.replaceChildren(strip('error', 'Enter a column name.'));
      label.focus();
      return;
    }
    try {
      await api.post('/api/fields', { entity, label: label.value.trim(), type: type.value });
      toast(`Column "${label.value.trim()}" added`);
      label.value = '';
      store.invalidateFields(entity);
      notifyChanged(entity);
      load();
    } catch (err) {
      msg.replaceChildren(strip('error', err.message));
    }
  }
  label.addEventListener('keydown', (e) => { if (e.key === 'Enter') add(); });

  const dlg = openDialog({
    title: `Columns · ${title}`,
    subtitle: 'Add your own columns. Hidden columns keep their values.',
    size: 'wide',
    body: h(
      'div',
      { style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
      listEl,
      h('div', { class: 'form-section', text: 'New column' }),
      h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center' } }, label, type, addBtn),
      msg,
    ),
    actions: [button('Done', { kind: 'primary', onClick: () => dlg.close() })],
  });
  await load();
}
