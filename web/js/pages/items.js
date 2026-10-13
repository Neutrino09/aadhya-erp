// Module → Purchase → Bill of Material (once Item Master Data): products (T2, T3, URBANIA; each is a Set in the database) and, for the
// selected product, the component lists of its items (LH, RH) in tabs
// (Sr. No. | Part No. | Component Name | Material | Qty | Unit | Rate/nos | Cost | Remark).
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { store } from '../store.js';
import { openColumnsDialog } from '../ui/columns.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { button, chip, emptyState, h, iconButton, isTempCode, statusChip, strip, tempNote } from '../ui/dom.js';
import { buildForm, extraFields } from '../ui/form.js';
import { money, num, plural } from '../ui/format.js';
import { openImportDialog } from '../ui/importer.js';
import { card, onDataChanged, pageFrame, searchBox } from '../ui/page.js';
import { openPopMenu } from '../ui/popmenu.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';
import { openPartForm } from './parts.js';
import { openSetsDialog } from './production.js';

async function openNewItem(items) {
  const parts = await api.get('/api/parts');
  const taken = new Set(items.map((i) => i.part_id));
  const options = parts
    .filter((p) => p.status === 'Active' && !taken.has(p.id))
    .sort((a, b) => (a.category === 'Finished Good' ? -1 : 0) - (b.category === 'Finished Good' ? -1 : 0))
    .map((p) => ({ value: p.id, code: p.part_no, label: p.part_name, meta: p.category }));
  const form = buildForm([
    { key: 'part_id', label: 'Item (from Part Master)', type: 'combo', required: true, options, span: 2,
      placeholder: 'Search part no. or name', hint: 'Usually a Finished Good, e.g. AS-60110 Hatrack LH. Production adds to this part’s stock.' },
    { key: 'notes', label: 'Notes', type: 'textarea', span: 2 },
  ]);
  const msg = h('div');
  const dlg = openDialog({
    title: 'New Item',
    subtitle: 'Choose the part this component list builds',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el),
    left: button('Create a new part first', { kind: 'ghost', iconName: 'plus', onClick: () => { dlg.close(); openPartForm(); } }),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Create Item', { kind: 'primary', onClick: save })],
  });
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    dlg.setBusy(true);
    try {
      const v = form.values();
      const item = await api.post('/api/items', { part_id: v.part_id, notes: v.notes });
      dlg.close();
      toast(`Item ${item.item_code} created. Add its components next.`);
      location.hash = `#/items/${item.id}`;
      notifyChanged('item');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

async function openLineForm(item, line = null) {
  const [parts, defs] = await Promise.all([api.get('/api/parts'), store.fields('item_line')]);
  const byId = new Map(parts.map((p) => [p.id, p]));
  const options = parts
    .filter((p) => p.id !== item.part_id && (p.status === 'Active' || (line && p.id === line.part_id)))
    .map((p) => ({ value: p.id, code: p.part_no, label: p.part_name, meta: `${p.unit} · ${p.category}` }));
  const nextSr = Math.max(0, ...item.lines.map((l) => l.sr_no)) + 1;
  const unitEl = h('span', { class: 'muted' });
  const costEl = h('input', { class: 'input', readonly: true, tabindex: '-1' });

  const form = buildForm(
    [
      { key: 'part_id', label: 'Part No.', type: 'combo', required: true, options, span: 2, placeholder: 'Search part no. or name',
        onChange: (id) => {
          const p = byId.get(id);
          if (p && (!form.get('component_name') || form.get('component_name') === lastName)) form.set('component_name', p.part_name);
          lastName = p ? p.part_name : '';
          unitEl.textContent = p ? `Unit: ${p.unit}` : '';
        } },
      { key: 'sr_no', label: 'Sr. No.', type: 'number', min: 1, step: 1, value: line ? line.sr_no : nextSr },
      { key: 'component_name', label: 'Component Name', maxlength: 200, hint: 'Defaults to the part name.' },
      { key: 'material', label: 'Material', maxlength: 80, placeholder: 'e.g. ABS, FE410, AL-6063' },
      { key: 'qty', label: 'Qty per item', type: 'number', required: true, min: 0, onInput: updateCost,
        validate: (v) => (v !== null && v <= 0 ? 'Qty must be greater than 0' : '') },
      { key: 'rate', label: 'Rate/nos (₹)', type: 'number', min: 0, onInput: updateCost },
      { key: 'remark', label: 'Remark', type: 'textarea', span: 2, maxlength: 2000 },
      ...extraFields(defs),
    ],
    line || {},
  );
  let lastName = line ? line.component_name : '';
  function updateCost() {
    const q = Number(form.get('qty') || 0);
    const r = Number(form.get('rate') || 0);
    costEl.value = money(q * r);
  }
  // cost + unit readout under the grid
  const readout = h('div', { class: 'form-grid' },
    h('div', { class: 'field' }, h('label', { class: 'field-label', text: 'Cost (Qty × Rate/nos)' }), costEl),
    h('div', { class: 'field', style: { justifyContent: 'flex-end' } }, unitEl));
  if (line) {
    const p = byId.get(line.part_id);
    unitEl.textContent = p ? `Unit: ${p.unit}` : '';
  }
  updateCost();

  const msg = h('div');
  const dlg = openDialog({
    title: line ? `Edit line ${line.sr_no} · ${line.part_no}` : `Add component to ${item.item_code}`,
    subtitle: item.item_name,
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el, readout),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button(line ? 'Save' : 'Add line', { kind: 'primary', onClick: save })],
  });
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    const body = {
      part_id: v.part_id, sr_no: v.sr_no || null, component_name: v.component_name, material: v.material,
      qty: v.qty, rate: v.rate || 0, remark: v.remark, extra: v.extra,
    };
    dlg.setBusy(true);
    try {
      if (line) await api.put(`/api/items/${item.id}/lines/${line.id}`, body);
      else await api.post(`/api/items/${item.id}/lines`, body);
      dlg.close();
      toast(line ? 'Line saved' : 'Component added');
      notifyChanged('item');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

async function lineStatus(item, line, status) {
  try {
    await api.post(`/api/items/${item.id}/lines/${line.id}/status`, { status });
    toast(status === 'Active' ? `Line ${line.sr_no} active again` : `Line ${line.sr_no} deactivated; it no longer counts in cost or production`);
    notifyChanged('item');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function deleteLine(item, line) {
  const ok = await confirmDialog({
    title: `Remove line ${line.sr_no}?`,
    message: `${line.part_no} ${line.component_name} will be removed from ${item.item_code}. Past production is not affected.`,
    confirmLabel: 'Remove',
    tone: 'danger',
  });
  if (!ok) return;
  try {
    await api.del(`/api/items/${item.id}/lines/${line.id}`);
    toast('Line removed');
    notifyChanged('item');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function itemStatus(item, status) {
  if (status === 'Inactive') {
    const ok = await confirmDialog({
      title: `Deactivate ${item.item_code}?`,
      message: 'The component list is kept, but the item can’t be selected in Production Planning until you activate it again.',
      confirmLabel: 'Deactivate',
      tone: 'danger',
    });
    if (!ok) return;
  }
  try {
    await api.put(`/api/items/${item.id}`, { status });
    toast(`${item.item_code} is now ${status.toLowerCase()}`);
    notifyChanged('item');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function deleteItem(item) {
  const ok = await confirmDialog({
    title: `Delete ${item.item_code}?`,
    message: 'Its component list will be deleted. The part stays in Part Master.',
    confirmLabel: 'Delete',
    tone: 'danger',
  });
  if (!ok) return;
  try {
    await api.del(`/api/items/${item.id}`);
    toast(`${item.item_code} deleted`);
    location.hash = '#/items';
    notifyChanged('item');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

export async function render(root, params, query) {
  const selectedSet = query && query.get('set') ? Number(query.get('set')) : null;
  let items = [];
  let sets = [];
  let current = null;
  let defs = [];
  let showInactive = true;
  const selectedId = params.id ? Number(params.id) : null;

  const frame = pageFrame(root, {
    crumbs: 'Purchase',
    title: 'Bill of Material',
    subtitle: 'Products and the parts that go into each, in the same layout as the cost break-up sheet.',
    actions: [
      button('Products (sets)', { iconName: 'layers', onClick: () => openSetsDialog() }),
      button('New Item', { kind: 'primary', iconName: 'plus', onClick: () => openNewItem(items) }),
    ],
  });

  const listEl = h('ul', { class: 'item-list' });
  const detail = h('div');
  frame.body.append(h('div', { class: 'master-detail' }, card({ title: 'Products', flush: true, body: listEl }), detail));

  // A product is a Set: the items built together (T2 = one LH + one RH). Active products first.
  const byId = () => new Map(items.map((i) => [i.id, i]));
  function products() {
    const lookup = byId();
    return [...sets]
      .sort((a, b) => (a.status !== 'Active') - (b.status !== 'Active') || a.code.localeCompare(b.code))
      .map((s) => {
        const parts = s.lines.map((l) => ({ line: l, item: lookup.get(l.item_id) })).filter((x) => x.item);
        const active = parts.filter((x) => x.item.status === 'Active');  // an inactive item can't be produced: not in the cost
        return {
          set: s, items: parts.map((x) => x.item), inactiveItems: parts.length - active.length,
          costPerSet: active.reduce((sum, x) => sum + x.item.total_cost * x.line.qty, 0),
        };
      });
  }
  // The product shown for an item: the one chosen in the address (?set=ID) when the item belongs to it, else the first one
  // (two products can share an item, e.g. T2-SET and a "LH only" set).
  const productOf = (itemId) => {
    const all = products().filter((p) => p.items.some((i) => i.id === itemId));
    return all.find((p) => p.set.id === selectedSet) || all[0] || null;
  };
  const hashFor = (itemId, setId) => `#/items/${itemId}?set=${setId}`;
  const looseItems = () => {
    const inProduct = new Set(products().flatMap((p) => p.items.map((i) => i.id)));
    return items.filter((i) => !inProduct.has(i.id));
  };

  const search = searchBox('Search lines…', (q) => table.setSearch(q));
  const inactiveBox = h('input', { type: 'checkbox', checked: true });
  inactiveBox.addEventListener('change', () => { showInactive = inactiveBox.checked; applyFilter(); });
  const count = h('span', { class: 'count-pill' });

  const table = dataTable({
    columns: [],
    rows: [],
    rowClass: (r) => (r.status === 'Active' ? '' : 'dim'),
    searchText: (r) => `${r.sr_no} ${r.part_no} ${r.component_name} ${r.material} ${r.remark} ${Object.values(r.extra || {}).join(' ')}`,
    sort: { key: 'sr_no', dir: 1 },
    onRowClick: (r) => openLineForm(current, r),
    empty: (q, total) =>
      total
        ? emptyState('No lines match', 'Try a different search.')
        : emptyState('No components yet', 'Add the parts that go into one of this item, or import them from Excel.',
            button('Add line', { kind: 'primary', iconName: 'plus', onClick: () => openLineForm(current) })),
    dense: true,
    footer: (rows) => {
      if (!current || !current.lines.length) return null;
      const active = rows.filter((r) => r.status === 'Active');
      // Sum the unrounded Qty × Rate so the total matches "Cost per item" exactly.
      const sum = active.reduce((s, r) => s + r.qty * r.rate, 0);
      const filtered = rows.length < current.lines.length;
      const cols = tableColumns().length;
      return h('tr', {},
        h('td', { colspan: '7', text: `Sum of ${plural(active.length, 'active line')}${filtered ? ' shown' : ''}` }),
        h('td', { class: 'num', text: money(sum) }),
        h('td', { class: 'muted', colspan: String(cols - 8), text: filtered ? 'filtered' : 'per item' }));
    },
  });
  table.el.addEventListener('table:rendered', (e) => {
    if (current) count.textContent = `${e.detail.count} of ${plural(current.lines.length, 'line')}`;
  });

  function tableColumns() {
    return [
      { key: 'sr_no', label: 'Sr. No.', align: 'num' },
      { key: 'part_no', label: 'Part No.', render: (r) => h('div', { class: 'nowrap' },
        h('span', { class: 'cell-main' }, r.part_no),
        r.status !== 'Active' ? h('span', { style: { marginLeft: '6px' } }, chip('Inactive')) : null,
        r.part_status !== 'Active' ? h('div', { class: 'cell-sub', text: 'Part is inactive' }) : null,
        isTempCode(r.part_no) ? tempNote() : null) },
      { key: 'component_name', label: 'Component Name' },
      { key: 'material', label: 'Material' },
      { key: 'qty', label: 'Qty', align: 'num', render: (r) => num(r.qty, 4) },
      { key: 'unit', label: 'Unit' },
      { key: 'rate', label: 'Rate/nos', align: 'num', render: (r) => money(r.rate) },
      { key: 'cost', label: 'Cost', align: 'num', render: (r) => money(r.cost) },
      { key: 'remark', label: 'Remark', render: (r) => (r.remark ? h('div', { class: 'clip-sm', title: r.remark, text: r.remark }) : '') },
      ...defs.map((d) => ({ key: `x_${d.key}`, label: d.label, align: d.type === 'number' ? 'num' : '',
        sortValue: (r) => r.extra?.[d.key] ?? '', render: (r) => String(r.extra?.[d.key] ?? '') })),
      {
        key: 'actions',
        label: '',
        render: (r) =>
          h('div', {},
            iconButton('edit', 'Edit line', () => openLineForm(current, r)),
            iconButton('more', 'More actions', (e) =>
              openPopMenu(e.currentTarget, [
                r.status === 'Active'
                  ? { label: 'Deactivate line', icon: 'power', onClick: () => lineStatus(current, r, 'Inactive') }
                  : { label: 'Activate line', icon: 'power', onClick: () => lineStatus(current, r, 'Active') },
                'sep',
                { label: 'Remove line', icon: 'trash', danger: true, onClick: () => deleteLine(current, r) },
              ]),
            ),
          ),
      },
    ];
  }

  function applyFilter() {
    table.setFilter((r) => showInactive || r.status === 'Active');
  }

  function renderList() {
    const prods = products();
    const loose = looseItems();
    if (!prods.length && !loose.length) {
      listEl.replaceChildren(h('li', {}, emptyState('No products yet',
        'Create an item for each hatrack (LH, RH), then group them as a product under Products (sets).')));
      return;
    }
    const here = current ? productOf(current.id) : null;
    const itemButton = (i) => h('li', {},
      h('button', {
        type: 'button',
        'aria-current': String(Boolean(current && current.id === i.id)),
        onclick: () => { location.hash = `#/items/${i.id}`; },
      },
      h('span', { class: 'il-code' }, i.item_code, i.status !== 'Active' ? chip('Inactive') : null),
      h('span', { class: 'il-name', text: i.item_name }),
      h('span', { class: 'il-meta', text: `${plural(i.line_count, 'component')} · ${money(i.total_cost)}` })));
    listEl.replaceChildren(
      ...prods.map((p) =>
        h('li', {},
          h('button', {
            type: 'button',
            'aria-current': String(Boolean(here && here.set.id === p.set.id)),
            disabled: !p.items.length,
            title: p.items.length ? '' : 'This product has no items yet: add them under Products (sets).',
            onclick: () => { location.hash = hashFor(p.items[0].id, p.set.id); },
          },
          h('span', { class: 'il-code' }, p.set.code, p.set.status !== 'Active' ? chip('Inactive') : null),
          h('span', { class: 'il-name', text: p.set.name }),
          h('span', { class: 'il-meta', text: `${plural(p.items.length, 'item')} · ${money(p.costPerSet)} per set${p.inactiveItems ? ` (${plural(p.inactiveItems, 'inactive item')} not counted)` : ''}` })),
        )),
      ...(loose.length ? [h('li', { class: 'il-heading', text: 'Items not in a product' }), ...loose.map(itemButton)] : []),
    );
  }

  function renderDetail() {
    if (!current) {
      detail.replaceChildren(card({ body: emptyState('Choose a product', 'Pick a product on the left, or create a new item.',
        button('New Item', { kind: 'primary', iconName: 'plus', onClick: () => openNewItem(items) })) }));
      return;
    }
    const it = current;
    const product = productOf(it.id);
    // T2 opens to its LH and RH: one tab for each item of the product
    const productHead = product ? h('div', {},
      h('div', { class: 'detail-head', style: { paddingBottom: '8px' } },
        h('div', {},
          h('div', { class: 'muted', style: { fontSize: '12.5px' }, text: 'Product' }),
          h('h2', {}, `${product.set.code} · ${product.set.name}`),
          h('div', { class: 'ink-2', style: { marginTop: '4px', fontSize: '13px' },
            text: `${product.items.map((i) => `${num(product.set.lines.find((l) => l.item_id === i.id).qty)} × ${i.item_code}`).join(' + ')} per set` })),
        h('div', { class: 'detail-figs' },
          h('div', { class: 'fig' }, h('small', { text: 'Cost per set' }), h('strong', { text: money(product.costPerSet) })))),
      h('div', { class: 'tabs', role: 'tablist' },
        product.items.map((i) => h('button', {
          class: 'tab', type: 'button', role: 'tab', 'aria-selected': String(i.id === it.id),
          onclick: () => { location.hash = hashFor(i.id, product.set.id); },
        }, `${i.item_code} · ${i.item_name}`)))) : null;
    const head = h('div', { class: 'detail-head' },
      h('div', {},
        h('div', { class: 'muted', style: { fontSize: '12.5px' }, text: 'Item' }),
        h('h2', {}, `${it.item_code} · ${it.item_name}`),
        h('div', { style: { marginTop: '6px', display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } },
          statusChip(it.status),
          it.description ? h('span', { class: 'muted', text: it.description }) : null),
        it.notes ? h('div', { class: 'ink-2', style: { marginTop: '6px', fontSize: '13px', maxWidth: '640px' }, text: it.notes }) : null,
      ),
      h('div', { class: 'detail-figs' },
        h('div', { class: 'fig' }, h('small', { text: 'Active components' }), h('strong', { text: num(it.line_count, 0) })),
        h('div', { class: 'fig' }, h('small', { text: 'Cost per item' }), h('strong', { text: money(it.total_cost) })),
      ),
    );
    const toolbar = h('div', { class: 'toolbar' },
      search.el,
      h('label', { class: 'check' }, inactiveBox, 'Show inactive lines'),
      h('div', { class: 'spacer' }),
      count,
      session.is('owner') ? button('Columns', { iconName: 'columns', onClick: () => openColumnsDialog('item_line', 'Bill of Material') }) : null,  // a setting: owner only
      button('Import', {
        iconName: 'upload',
        onClick: () =>
          openImportDialog({
            title: `Import components into ${it.item_code}`,
            endpoint: `/api/items/${it.id}/import`,
            help: 'Rows are matched on Part No.: existing lines are updated, new ones added. Columns: Part No. and Qty are needed; Sr. No., Component Name, Material, Unit, Rate/nos and Remark are optional. Title rows above the header and a Sum/Total row are fine.',
            options: [{ key: 'create_missing_parts', label: 'Create missing parts in Part Master', value: true }],
            summary: (r) => `${r.created} new lines, ${r.updated} updated, ${r.unchanged} unchanged${r.parts_created ? `, ${r.parts_created} new parts` : ''}`,
            onDone: () => { notifyChanged('item'); notifyChanged('part'); },
          }),
      }),
      button('Export', { iconName: 'download', onClick: () => api.download(`/api/items/${it.id}/export`, `${it.item_code}.xlsx`) }),
      iconButton('more', 'Item actions', (e) =>
        openPopMenu(e.currentTarget, [
          { label: 'Edit notes', icon: 'edit', onClick: () => editNotes(it) },
          it.status === 'Active'
            ? { label: 'Deactivate item', icon: 'power', onClick: () => itemStatus(it, 'Inactive') }
            : { label: 'Activate item', icon: 'power', onClick: () => itemStatus(it, 'Active') },
          'sep',
          { label: 'Delete item', icon: 'trash', danger: true, disabled: it.produced,
            title: it.produced ? 'Items with production can’t be deleted. Deactivate instead.' : '', onClick: () => deleteItem(it) },
        ]),
      ),
      button('Add line', { kind: 'primary', iconName: 'plus', onClick: () => openLineForm(it) }),
    );
    detail.replaceChildren(h('section', { class: 'card' }, productHead, head, toolbar, table.el));
  }

  async function editNotes(it) {
    const form = buildForm([{ key: 'notes', label: 'Notes', type: 'textarea', span: 2 }], { notes: it.notes });
    const dlg = openDialog({
      title: `Notes · ${it.item_code}`,
      body: form.el,
      actions: [button('Cancel', { onClick: () => dlg.close() }), button('Save', { kind: 'primary', onClick: async () => {
        await api.put(`/api/items/${it.id}`, { notes: form.get('notes') });
        dlg.close();
        toast('Notes saved');
        notifyChanged('item');
      } })],
    });
  }

  async function load() {
    [items, sets, defs] = await Promise.all([api.get('/api/items'), api.get('/api/sets'), store.fields('item_line')]);
    const firstProduct = products().find((p) => p.items.length);
    const wanted = selectedId || (current && current.id) || (firstProduct && firstProduct.items[0].id) || (items[0] && items[0].id);
    current = wanted && items.some((i) => i.id === wanted) ? await api.get(`/api/items/${wanted}`) : null;
    renderList();
    table.setColumns(tableColumns());
    applyFilter();
    table.setRows(current ? current.lines : []);
    renderDetail();
    frame.setSubtitle(`${plural(sets.length, 'product')} and ${plural(items.length, 'item')}. Component lists in the same layout as the cost break-up sheet.`);
  }

  await load();
  return onDataChanged((entity) => { if (['item', 'part', 'item_line', 'set'].includes(entity)) load(); });
}
