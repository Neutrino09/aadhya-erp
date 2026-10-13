// Module → Purchase → Part Master, New → Part Create, and the part detail view.
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { store } from '../store.js';
import { openColumnsDialog } from '../ui/columns.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { TEMP_CODE_HINT, button, chip, emptyState, h, iconButton, isTempCode, statusChip, stockChip, strip, tempNote } from '../ui/dom.js';
import { buildForm, extraFields } from '../ui/form.js';
import { dateTime, money, num, signed } from '../ui/format.js';
import { openImportDialog } from '../ui/importer.js';
import { card, onDataChanged, pageFrame, searchBox, selectBox } from '../ui/page.js';
import { openPopMenu } from '../ui/popmenu.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';

// Owner and Accounts change Part Master; everyone else only looks (the server checks it again).
const canEdit = () => session.is('owner', 'accounts');

function submitOnEnter(formEl, save) {
  formEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.tagName === 'INPUT' && !e.target.closest('.combo')) {
      e.preventDefault();
      save();
    }
  });
}

export async function openPartForm(part = null) {
  const [meta, defs] = await Promise.all([store.meta(), store.fields('part')]);
  const form = buildForm(
    [
      {
        key: 'part_no', label: 'Part No.', required: true, maxlength: 60, placeholder: 'e.g. AP10002',
        hint: part ? 'History stays linked if you change it.' : 'Must be unique. Letters, numbers and - _ . / are fine.',
      },
      { key: 'part_name', label: 'Part Name', required: true, maxlength: 200, placeholder: 'e.g. Air Vent' },
      { key: 'description', label: 'Description', type: 'textarea', span: 2, maxlength: 2000 },
      { key: 'category', label: 'Category', type: 'datalist', required: true, options: meta.categories, placeholder: 'Choose or type a category' },
      { key: 'unit', label: 'Unit', type: 'datalist', required: true, options: meta.units, placeholder: 'e.g. Nos, Kg, Mtr',
        hint: part && part.in_use ? "Can't change after stock is posted." : '' },
      { key: 'source', label: 'Source', type: 'select', placeholder: 'Not set', options: meta.sources || [],
        hint: 'Where the part comes from.' },
      { key: 'lead_days', label: 'Delivery days', type: 'number', min: 0, step: 1, placeholder: 'e.g. 20',
        hint: 'Days from ordering to arrival. Used for the suggested stock levels.',
        validate: (v) => (v !== null && (!Number.isInteger(v) || v > 365) ? 'Use whole days, 0 to 365' : '') },
      ...extraFields(defs),
    ],
    part || {},
  );
  const msg = h('div');
  const dlg = openDialog({
    title: part ? `Edit part ${part.part_no}` : 'Create Part',
    subtitle: part ? part.part_name : 'Add a new part to Part Master',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button(part ? 'Save' : 'Create Part', { kind: 'primary', onClick: save })],
  });
  submitOnEnter(form.el, save);

  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    const body = {
      part_no: v.part_no, part_name: v.part_name, description: v.description, category: v.category, unit: v.unit,
      status: part ? part.status : 'Active', extra: v.extra, source: v.source || '', lead_days: v.lead_days,
    };
    dlg.setBusy(true);
    try {
      const saved = part ? await api.put(`/api/parts/${part.id}`, body) : await api.post('/api/parts', body);
      dlg.close();
      const onMaster = location.hash.startsWith('#/parts');
      toast(part ? `Part ${saved.part_no} saved` : `Part ${saved.part_no} created`, {
        action: !part && !onMaster ? { label: 'Open Part Master', onClick: () => { location.hash = '#/parts'; } } : null,
      });
      notifyChanged('part');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
      if (err.status === 409) form.setError('part_no', err.message);
    }
  }
}

export async function setPartStatus(part, status) {
  if (status === 'Inactive') {
    const ok = await confirmDialog({
      title: `Deactivate ${part.part_no}?`,
      message: 'The part stays in all history, but it can’t be used in new stock entries, item lines or sales until you activate it again.',
      confirmLabel: 'Deactivate',
      tone: 'danger',
    });
    if (!ok) return;
  }
  try {
    await api.post(`/api/parts/${part.id}/status`, { status });
    toast(`${part.part_no} is now ${status.toLowerCase()}`);
    notifyChanged('part');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function deletePart(part) {
  const ok = await confirmDialog({
    title: `Delete ${part.part_no}?`,
    message: 'This part has never been used, so it can be deleted permanently.',
    confirmLabel: 'Delete',
    tone: 'danger',
  });
  if (!ok) return;
  try {
    await api.del(`/api/parts/${part.id}`);
    toast(`${part.part_no} deleted`);
    notifyChanged('part');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

export async function openPartView(partId) {
  const [p, defs] = await Promise.all([api.get(`/api/parts/${partId}`), store.fields('part')]);
  const inv = p.inventory;
  const extras = defs.filter((d) => p.extra[d.key] !== undefined && p.extra[d.key] !== '');
  const dl = h('dl', { class: 'dl' });
  const pairs = [
    ['Part No.', isTempCode(p.part_no) ? h('span', { title: TEMP_CODE_HINT }, p.part_no, ' ', chip('Temporary code', 'info')) : p.part_no],
    ['Part Name', p.part_name], ['Description', p.description || '—'], ['Category', p.category],
    ['Unit', p.unit], ['Source', p.source || '—'], ['Delivery days', p.lead_days === null ? '—' : `${p.lead_days} ${p.lead_days === 1 ? 'day' : 'days'}`],
    ['Status', statusChip(p.status)], ...extras.map((d) => [d.label, String(p.extra[d.key])]),
  ];
  dl.replaceChildren(...pairs.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', {}, v)]));

  const stock = h(
    'div',
    { class: 'grid grid-4', style: { gap: '10px' } },
    [
      ['On hand', `${num(inv.qty_on_hand)} ${p.unit}`],
      session.is('owner', 'accounts') ? ['Stock value', money(inv.value)] : null,
      ['Low / critical level', `${num(inv.min_level)} / ${num(inv.critical_level)}`],
      ['Status', stockChip(inv.stock_status, inv.stock_status_label)],
    ].filter(Boolean).map(([k, v]) => h('div', { class: 'card', style: { padding: '10px 12px', boxShadow: 'none' } }, h('div', { class: 'muted', style: { fontSize: '12px' }, text: k }), h('div', { style: { fontWeight: 600, marginTop: '2px' } }, v))),
  );

  const usedIn = p.used_in.length
    ? h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, h('th', { text: 'Item' }), h('th', { text: 'Name' }), h('th', { class: 'num', text: 'Sr. No.' }), h('th', { class: 'num', text: 'Qty per item' }))),
        h('tbody', {}, p.used_in.map((u) => h('tr', { class: u.line_status === 'Active' ? '' : 'dim' },
          h('td', { class: 'cell-main', text: u.item_code }), h('td', { text: u.item_name }), h('td', { class: 'num', text: String(u.sr_no) }),
          h('td', { class: 'num', text: `${num(u.qty)} ${p.unit}` })))))
    : h('p', { class: 'muted', style: { margin: 0 }, text: 'Not used in any Bill of Material yet.' });

  const moves = p.transactions.length
    ? h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, h('th', { text: 'When' }), h('th', { text: 'Type' }), h('th', { text: 'Reference' }), h('th', { class: 'num', text: 'Qty' }), h('th', { class: 'num', text: 'Balance' }))),
        h('tbody', {}, p.transactions.map((t) => h('tr', {},
          h('td', { class: 'nowrap', text: dateTime(t.posted_at) }), h('td', { text: t.type_label }), h('td', { text: t.reference || '—' }),
          h('td', { class: `num ${t.qty < 0 ? 'qty-out' : 'qty-in'}`, text: signed(t.qty) }), h('td', { class: 'num', text: num(t.balance_after) })))))
    : h('p', { class: 'muted', style: { margin: 0 }, text: 'No stock movements yet.' });

  const dlg = openDialog({
    title: `${p.part_no} · ${p.part_name}`,
    subtitle: 'Part details',
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '16px' } },
      dl,
      h('div', { class: 'form-section', text: 'Stock' }), stock,
      h('div', { class: 'form-section', text: 'Used in' }), usedIn,
      h('div', { class: 'form-section', text: 'Recent stock movements' }), moves,
    ),
    left: canEdit() ? button(p.status === 'Active' ? 'Deactivate' : 'Activate', {
      kind: 'ghost danger',
      iconName: 'power',
      onClick: () => { dlg.close(); setPartStatus(p, p.status === 'Active' ? 'Inactive' : 'Active'); },
    }) : null,
    actions: [
      button('Close', { onClick: () => dlg.close() }),
      canEdit() ? button('Edit', { kind: 'primary', iconName: 'edit', onClick: () => { dlg.close(); openPartForm(p); } }) : null,
    ].filter(Boolean),
  });
}

export async function render(root) {
  let parts = [];
  let defs = [];
  let category = '';
  let source = '';
  let status = 'Active';

  const frame = pageFrame(root, {
    crumbs: 'Purchase',
    title: 'Part Master',
    subtitle: 'Every part the company stocks: components, raw material, consumables and finished goods.',
    actions: [
      session.is('owner') ? button('Columns', { iconName: 'columns', onClick: () => openColumnsDialog('part', 'Part Master') }) : null,
      !canEdit() ? null : button('Import', {
        iconName: 'upload',
        onClick: () =>
          openImportDialog({
            title: 'Import parts',
            endpoint: '/api/parts/import',
            help: 'Rows are matched on Part No.: new numbers are created, existing ones updated. Needed columns: Part No., Part Name, Category, Unit (Description, Status, Source and Delivery days optional). Tip: Export gives you a file in the right format.',
            summary: (r) => `${r.created} new, ${r.updated} updated, ${r.unchanged} unchanged`,
            onDone: () => notifyChanged('part'),
          }),
      }),
      button('Export', { iconName: 'download', onClick: () => api.download('/api/parts/export', 'part_master.xlsx') }),
      canEdit() ? button('Create Part', { kind: 'primary', iconName: 'plus', onClick: () => openPartForm() }) : null,
    ].filter(Boolean),
  });

  const search = searchBox('Search part no., name, description…', (q) => table.setSearch(q));
  const catSelect = selectBox([{ value: '', label: 'All categories' }], { label: 'Category', onChange: (v) => { category = v; applyFilter(); } });
  const sourceSelect = selectBox([{ value: '', label: 'All sources' }], { label: 'Source', onChange: (v) => { source = v; applyFilter(); } });
  const statusSelect = selectBox(
    [{ value: 'Active', label: 'Active' }, { value: 'Inactive', label: 'Inactive' }, { value: '', label: 'All statuses' }],
    { label: 'Status', value: 'Active', onChange: (v) => { status = v; applyFilter(); } },
  );
  const count = h('span', { class: 'count-pill' });

  const table = dataTable({
    columns: [],
    rows: [],
    rowKey: (r) => r.id,
    onRowClick: (r) => openPartView(r.id),
    rowClass: (r) => (r.status === 'Active' ? '' : 'dim'),
    searchText: (r) => `${r.part_no} ${r.part_name} ${r.description} ${r.category} ${Object.values(r.extra || {}).join(' ')}`,
    sort: { key: 'part_no', dir: 1 },
    empty: (q, total) =>
      total
        ? emptyState('No parts match', 'Try a different search or filter.')
        : emptyState('No parts yet', 'Create your first part or import a list from Excel.',
            canEdit() ? button('Create Part', { kind: 'primary', iconName: 'plus', onClick: () => openPartForm() }) : null),
  });
  table.el.addEventListener('table:rendered', (e) => { count.textContent = `${e.detail.count} of ${parts.length} parts`; });


  function columns() {
    return [
      { key: 'part_no', label: 'Part No.', render: (r) => h('div', { class: 'nowrap' },
        h('span', { class: 'cell-main', text: r.part_no }), isTempCode(r.part_no) ? tempNote() : null) },
      { key: 'part_name', label: 'Part Name' },
      { key: 'description', label: 'Description', render: (r) => h('div', { class: 'clip', title: r.description, text: r.description || '' }) },
      { key: 'category', label: 'Category' },
      { key: 'unit', label: 'Unit' },
      { key: 'source', label: 'Source', render: (r) => r.source || '' },
      { key: 'lead_days', label: 'Delivery days', align: 'num', sortValue: (r) => r.lead_days ?? -1,
        render: (r) => (r.lead_days === null ? '' : String(r.lead_days)) },
      ...defs.map((d) => ({
        key: `x_${d.key}`,
        label: d.label,
        align: d.type === 'number' ? 'num' : '',
        sortValue: (r) => r.extra?.[d.key] ?? '',
        render: (r) => (r.extra?.[d.key] ?? '') === '' ? '' : String(r.extra[d.key]),
      })),
      { key: 'status', label: 'Status', render: (r) => statusChip(r.status) },
      {
        key: 'actions',
        label: '',
        render: (r) =>
          h('div', {},
            iconButton('eye', 'View', () => openPartView(r.id)),
            canEdit() ? iconButton('edit', 'Edit', () => openPartForm(r)) : null,
            !canEdit() ? null : iconButton('more', 'More actions', (e) =>
              openPopMenu(e.currentTarget, [
                r.status === 'Active'
                  ? { label: 'Deactivate', icon: 'power', onClick: () => setPartStatus(r, 'Inactive') }
                  : { label: 'Activate', icon: 'power', onClick: () => setPartStatus(r, 'Active') },
                'sep',
                {
                  label: 'Delete',
                  icon: 'trash',
                  danger: true,
                  disabled: r.in_use,
                  title: r.in_use ? 'Used parts can’t be deleted. Deactivate instead.' : '',
                  onClick: () => deletePart(r),
                },
              ]),
            ),
          ),
      },
    ];
  }

  function applyFilter() {
    table.setFilter((r) => (!category || r.category === category) && (!status || r.status === status)
      && (!source || (source === '-' ? !r.source : r.source === source)));
  }

  const body = h('div', {},
    h('div', { class: 'toolbar' }, search.el, catSelect, sourceSelect, statusSelect, h('div', { class: 'spacer' }), count),
    table.el,
  );
  frame.body.append(card({ body, flush: true }));

  async function load() {
    [parts, defs] = await Promise.all([api.get('/api/parts'), store.fields('part')]);
    const cats = [...new Set(parts.map((p) => p.category).filter(Boolean))].sort();
    catSelect.replaceChildren(h('option', { value: '', text: 'All categories' }), ...cats.map((c) => h('option', { value: c, text: c })));
    catSelect.value = cats.includes(category) ? category : '';
    const meta = await store.meta();
    sourceSelect.replaceChildren(h('option', { value: '', text: 'All sources' }),
      ...(meta.sources || []).map((s) => h('option', { value: s, text: s })), h('option', { value: '-', text: 'Not set' }));
    sourceSelect.value = source;
    table.setColumns(columns());
    applyFilter();
    table.setRows(parts);
    const inactive = parts.filter((p) => p.status !== 'Active').length;
    frame.setSubtitle(`${num(parts.length, 0)} parts${inactive ? ` · ${inactive} inactive` : ''}. Components, raw material, consumables and finished goods.`);
  }

  await load();
  return onDataChanged((entity) => { if (['part', 'inventory', 'item', 'production', 'sale'].includes(entity)) load(); });
}
