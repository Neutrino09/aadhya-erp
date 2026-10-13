// Inventory → Inventory: stock on hand, stock in, adjustments, levels and the stock ledger.
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { button, emptyState, h, iconButton, isTempCode, stockChip, strip, tempNote } from '../ui/dom.js';
import { buildForm } from '../ui/form.js';
import { date, dateTime, money, num, plural, signed, todayIso } from '../ui/format.js';
import { openImportDialog } from '../ui/importer.js';
import { card, onDataChanged, pageFrame, searchBox, selectBox } from '../ui/page.js';
import { openPopMenu } from '../ui/popmenu.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';

// What this person may do here (the server checks it again; see app/permissions.py).
const can = {
  seeMoney: () => session.is('owner', 'accounts'),
  stockIn: () => session.is('owner', 'accounts', 'floor'),
  count: () => session.is('owner', 'floor'),       // count corrections and the stock-count import
  levels: () => session.is('owner'),
  rate: () => session.is('owner', 'accounts'),
};

async function partOptions(activeOnly = true) {
  const rows = await api.get('/api/inventory');
  return rows
    .filter((r) => !activeOnly || r.part_status === 'Active')
    .map((r) => ({ value: r.part_id, code: r.part_no, label: r.part_name, meta: `${num(r.qty_on_hand)} ${r.unit} in stock`, row: r }));
}

export async function openStockIn(preselect = null) {
  const options = await partOptions(true);
  const byId = new Map(options.map((o) => [o.value, o.row]));
  const info = h('div', { class: 'field-hint' });
  const form = buildForm([
    { key: 'part_id', label: 'Part', type: 'combo', required: true, options, span: 2, placeholder: 'Search part no. or name',
      value: preselect, onChange: (id) => showInfo(id) },
    { key: 'qty', label: 'Quantity received', type: 'number', required: true, min: 0,
      validate: (v) => (v !== null && v <= 0 ? 'Quantity must be greater than 0' : '') },
    can.seeMoney()
      ? { key: 'rate', label: 'Rate per unit (₹)', type: 'number', min: 0, hint: 'Optional. Becomes the part’s valuation rate.' }
      : null,
    { key: 'doc_date', label: 'Date', type: 'date', required: true, value: todayIso() },
    { key: 'reference', label: 'Invoice / GRN no.', maxlength: 120, placeholder: 'e.g. 26-27/0156' },
    { key: 'note', label: 'Note', type: 'textarea', span: 2 },
  ].filter(Boolean));
  function showInfo(id) {
    const r = byId.get(id);
    if (!can.seeMoney()) {
      info.textContent = r ? `On hand: ${num(r.qty_on_hand)} ${r.unit}` : '';
      return;
    }
    info.textContent = r ? `On hand: ${num(r.qty_on_hand)} ${r.unit} · current rate ${money(r.rate)}` : '';
    if (r && form.get('rate') === null && r.rate) form.set('rate', r.rate);
  }
  const msg = h('div');
  const dlg = openDialog({
    title: 'Stock In',
    subtitle: 'Record material received',
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el, info),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Save Stock In', { kind: 'primary', onClick: save })],
  });
  if (preselect) showInfo(preselect);
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    dlg.setBusy(true);
    try {
      const row = await api.post('/api/inventory/receipt', {
        part_id: v.part_id, qty: v.qty, rate: can.seeMoney() ? v.rate : null, doc_date: v.doc_date, reference: v.reference, note: v.note,
      });
      dlg.close();
      toast(`${row.part_no}: +${num(v.qty)} ${row.unit}. Now ${num(row.qty_on_hand)} in stock.`);
      notifyChanged('inventory');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

async function openAdjust(row) {
  const form = buildForm([
    { key: 'counted_qty', label: `Counted quantity (${row.unit})`, type: 'number', required: true, min: 0, value: row.qty_on_hand },
    { key: 'doc_date', label: 'Date', type: 'date', required: true, value: todayIso() },
    { key: 'reason', label: 'Reason', required: true, span: 2, maxlength: 200, placeholder: 'e.g. Physical count, damaged in store' },
  ]);
  const diff = h('div', { class: 'field-hint' });
  form.controls.counted_qty.input.addEventListener('input', () => {
    const c = form.get('counted_qty');
    diff.textContent = c === null ? '' : `Change: ${signed(c - row.qty_on_hand)} ${row.unit}`;
  });
  const msg = h('div');
  const dlg = openDialog({
    title: `Adjust stock · ${row.part_no}`,
    subtitle: `${row.part_name} · system stock ${num(row.qty_on_hand)} ${row.unit}`,
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el, diff),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Save adjustment', { kind: 'primary', onClick: save })],
  });
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    dlg.setBusy(true);
    try {
      const res = await api.post('/api/inventory/adjust', { part_id: row.part_id, counted_qty: v.counted_qty, reason: v.reason, doc_date: v.doc_date });
      dlg.close();
      toast(res.adjusted_by ? `${row.part_no} adjusted by ${signed(res.adjusted_by)} ${row.unit}` : `${row.part_no}: count matches, nothing changed`);
      notifyChanged('inventory');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

async function openLevels(row) {
  const levelsLocked = !can.levels();  // Accounts: the rate only
  const lockedHint = 'Only the owner changes levels.';
  const form = buildForm([
    { key: 'min_level', label: `Low stock level (${row.unit})`, type: 'number', min: 0, value: row.min_level, readonly: levelsLocked,
      hint: levelsLocked ? lockedHint : 'At or below this, the part shows as Low. 0 = not set.' },
    { key: 'critical_level', label: `Critical level (${row.unit})`, type: 'number', min: 0, value: row.critical_level, readonly: levelsLocked,
      hint: levelsLocked ? lockedHint : 'At or below this, the part shows as Critical. 0 = not set.' },
    { key: 'rate', label: 'Valuation rate per unit (₹)', type: 'number', min: 0, value: row.rate, span: 2,
      hint: 'Used for stock value. Updated automatically when a Stock In has a rate.' },
  ]);
  const msg = h('div');
  const dlg = openDialog({
    title: `${levelsLocked ? 'Rate' : 'Stock levels & rate'} · ${row.part_no}`,
    subtitle: row.part_name,
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Save', { kind: 'primary', onClick: save })],
  });
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    dlg.setBusy(true);
    try {
      // an empty rate box leaves the rate as it is (it doesn't set it to 0)
      if (levelsLocked && v.rate === null) { dlg.close(); return; }  // nothing to change
      const body = levelsLocked
        ? { rate: v.rate }
        : { min_level: v.min_level ?? 0, critical_level: v.critical_level ?? 0, rate: v.rate };
      await api.put(`/api/inventory/${row.part_id}/settings`, body);
      dlg.close();
      toast(levelsLocked ? `${row.part_no} rate saved` : `${row.part_no} levels saved`);
      notifyChanged('inventory');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

// Owner: low and critical levels worked out from the monthly plan and each part's delivery days
// (app/services/reorder.py). The server works them out again when they are applied.
async function openSuggestedLevels() {
  let data = await api.get('/api/reorder');
  const chosen = new Set(data.rows.filter((r) => r.differs).map((r) => r.part_id));
  const intro = h('div');
  const msg = h('div');
  const safety = h('input', { class: 'input', type: 'number', min: '0', max: '365', step: '1', inputmode: 'numeric',
    style: { width: '90px' }, value: String(data.safety_days), 'aria-label': 'Safety days' });
  const applyBtn = button('Use suggested levels', { kind: 'primary', onClick: apply });
  const table = dataTable({
    columns: [
      { key: 'pick', label: '', render: (r) => !r.differs ? '' : h('input', {
        type: 'checkbox', checked: chosen.has(r.part_id), 'aria-label': `Use the suggestion for ${r.part_no}`,
        onClick: (e) => e.stopPropagation(),
        onChange: (e) => { if (e.target.checked) chosen.add(r.part_id); else chosen.delete(r.part_id); refreshButton(); },
      }) },
      { key: 'part_no', label: 'Part', render: (r) => h('div', {}, h('div', { class: 'cell-main nowrap', text: r.part_no }), h('div', { class: 'cell-sub', text: r.part_name })) },
      { key: 'source', label: 'Source', render: (r) => r.source || '—' },
      { key: 'lead_days', label: 'Delivery days', align: 'num', sortValue: (r) => r.lead_days ?? -1,
        render: (r) => (r.lead_days === null ? h('span', { class: 'muted', text: 'not set' }) : String(r.lead_days)) },
      { key: 'per_day', label: 'Use a day', align: 'num', render: (r) => `${num(r.per_day)} ${r.unit}` },
      { key: 'min_level', label: 'Low now', align: 'num', render: (r) => num(r.min_level) },
      { key: 'critical_level', label: 'Critical now', align: 'num', render: (r) => num(r.critical_level) },
      { key: 'suggested_min_level', label: 'Suggested low', align: 'num', sortValue: (r) => r.suggested_min_level ?? -1,
        render: (r) => (r.suggested_min_level === null ? '—' : h('strong', { text: num(r.suggested_min_level) })) },
      { key: 'suggested_critical_level', label: 'Suggested critical', align: 'num', sortValue: (r) => r.suggested_critical_level ?? -1,
        render: (r) => (r.suggested_critical_level === null ? '—' : h('strong', { text: num(r.suggested_critical_level) })) },
    ],
    rows: data.rows,
    rowKey: (r) => r.part_id,
    rowClass: (r) => (r.suggested_min_level === null || !r.differs ? 'dim' : ''),
    sort: { key: 'part_no', dir: 1 },
    empty: () => emptyState('Nothing to suggest yet', 'Give a set its "Sets a month" in Production Planning → Sets.'),
  });

  function showIntro() {
    const plans = data.sets.map((s) => `${s.code}: ${num(s.monthly_plan)} sets a month`).join(', ');
    const noDays = data.rows.filter((r) => r.lead_days === null).length;
    intro.replaceChildren(...[  // DOM replaceChildren would print an empty slot as the word "null"
      data.sets.length
        ? strip('info', `Based on ${plans} (a month counted as ${data.days_per_month} days). Critical = enough stock for the delivery days; `
          + `below it, stock runs out before a new order arrives. Low = the delivery days plus the safety days: order at this point.`)
        : strip('warning', 'No set has a monthly plan yet. Add "Sets a month" to a set in Production Planning → Sets.'),
      noDays ? strip('warning', `${noDays} ${noDays === 1 ? 'part has' : 'parts have'} no delivery days yet: set them in Part Master to get a suggestion.`) : null,
    ].filter(Boolean));
  }
  function refreshButton() {
    const n = [...chosen].filter((id) => data.rows.some((r) => r.part_id === id && r.differs)).length;
    applyBtn.textContent = n ? `Use suggested levels for ${n} ${n === 1 ? 'part' : 'parts'}` : 'Use suggested levels';
    applyBtn.disabled = n === 0;
  }
  function show(next) {
    data = next;
    for (const id of [...chosen]) if (!data.rows.some((r) => r.part_id === id && r.differs)) chosen.delete(id);
    safety.value = String(data.safety_days);
    showIntro();
    table.setRows(data.rows);
    refreshButton();
  }

  async function saveSafety() {
    msg.replaceChildren();
    const days = Number(safety.value);
    if (!Number.isInteger(days) || days < 0 || days > 365) return msg.replaceChildren(strip('error', 'Safety days must be a whole number from 0 to 365.'));
    try {
      const differed = new Set(data.rows.filter((r) => r.differs).map((r) => r.part_id));
      const next = await api.put('/api/reorder/settings', { safety_days: days });
      // rows that now differ for the first time are ticked; a row the owner unticked stays unticked
      next.rows.filter((r) => r.differs && !differed.has(r.part_id)).forEach((r) => chosen.add(r.part_id));
      show(next);
      toast(`Safety days set to ${days}`);
    } catch (err) {
      msg.replaceChildren(strip('error', err.message));
    }
  }

  async function apply() {
    msg.replaceChildren();
    const picked = data.rows.filter((r) => chosen.has(r.part_id) && r.differs);
    if (!picked.length) return;
    const replacing = picked.filter((r) => r.min_level > 0 || r.critical_level > 0).length;
    if (replacing) {
      const ok = await confirmDialog({
        title: `Replace the levels of ${plural(replacing, 'part')}?`,
        message: `${plural(replacing, 'part')} already ${replacing === 1 ? 'has' : 'have'} a low or critical level, `
          + `set by hand or applied before. The suggestion replaces ${replacing === 1 ? 'it' : 'them'}.`,
        confirmLabel: 'Replace',
      });
      if (!ok) return;
    }
    dlg.setBusy(true);
    try {
      const next = await api.post('/api/reorder/apply', { part_ids: picked.map((r) => r.part_id) });
      chosen.clear();
      show(next);
      toast(next.applied ? `Levels updated for ${plural(next.applied, 'part')}` : 'Those levels were already set');
      notifyChanged('inventory');
    } catch (err) {
      msg.replaceChildren(strip('error', err.message));
      if (err.data?.reload) {  // something changed meanwhile: show the list as it is now
        try { show(await api.get('/api/reorder')); } catch { /* the message above is enough */ }
      }
    } finally {
      dlg.setBusy(false);
      refreshButton();
    }
  }

  const dlg = openDialog({
    title: 'Suggested stock levels',
    subtitle: 'From the monthly plan and each part’s delivery days',
    size: 'xxwide',  // nine columns: the suggested levels on the right must fit on a laptop
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      intro,
      h('div', { class: 'toolbar', style: { padding: 0 } },
        h('label', { class: 'field-label', style: { margin: 0 }, text: 'Safety days (extra stock on top of the delivery time)' }),
        safety, button('Save', { onClick: saveSafety })),
      msg,
      h('div', { class: 'card', style: { boxShadow: 'none' } }, h('div', { style: { maxHeight: '55vh', overflow: 'auto' } }, table.el))),
    actions: [button('Close', { onClick: () => dlg.close() }), applyBtn],
  });
  show(data);
}

async function openHistory(row) {
  const txns = await api.get(`/api/inventory/transactions?part_id=${row.part_id}&limit=200`);
  const table = dataTable({
    columns: txnColumns(false),
    rows: txns,
    sort: null,
    empty: () => emptyState('No movements yet', 'Stock In, production, sales and adjustments will show here.'),
  });
  const dlg = openDialog({
    title: `Stock movements · ${row.part_no}`,
    subtitle: `${row.part_name} · on hand ${num(row.qty_on_hand)} ${row.unit}`,
    size: 'xwide',
    body: h('div', { class: 'card', style: { boxShadow: 'none' } }, h('div', { style: { maxHeight: '60vh', overflow: 'auto' } }, table.el)),
    actions: [button('Close', { onClick: () => dlg.close() })],
  });
}

export function txnColumns(withPart = true) {
  return [
    { key: 'posted_at', label: 'Posted', render: (t) => h('span', { class: 'nowrap', text: dateTime(t.posted_at) }), sortValue: (t) => t.id },
    { key: 'doc_date', label: 'Date', render: (t) => h('span', { class: 'nowrap', text: date(t.doc_date) }) },
    ...(withPart
      ? [{ key: 'part_no', label: 'Part', render: (t) => h('div', {}, h('div', { class: 'cell-main nowrap', text: t.part_no }), h('div', { class: 'cell-sub', text: t.part_name })) }]
      : []),
    { key: 'type_label', label: 'Type' },
    { key: 'reference', label: 'Reference', render: (t) => t.reference || '—' },
    { key: 'qty', label: 'Qty', align: 'num', render: (t) => h('span', { class: t.qty < 0 ? 'qty-out' : 'qty-in', text: `${signed(t.qty)} ${t.unit}` }) },
    { key: 'balance_after', label: 'Balance', align: 'num', render: (t) => num(t.balance_after) },
    { key: 'note', label: 'Note', render: (t) => h('div', { class: 'clip', title: t.note, text: t.note }) },
  ];
}

export async function render(root, params, query) {
  let rows = [];
  let category = '';
  let status = query.get('status') || '';
  let tab = query.get('tab') || 'stock';

  const frame = pageFrame(root, {
    crumbs: 'Inventory',
    title: 'Inventory',
    subtitle: 'Stock on hand for every active part.',
    actions: [
      can.count() ? button('Import stock count', {
        iconName: 'upload',
        onClick: () =>
          openImportDialog({
            title: 'Import stock count',
            endpoint: '/api/inventory/import',
            help: can.levels()
              ? 'Sets on-hand stock to the counted quantity for each Part No. (the difference is posted as an adjustment). Optional columns Rate, Low Level and Critical Level update those settings too. Use it for opening stock.'
              : 'Sets on-hand stock to the counted quantity for each Part No. (the difference is posted as an adjustment). Needed columns: Part No. and Counted Qty. Leave out Rate. Low and critical levels in the file are left as they are: only the owner sets levels.',
            summary: (r) => `${r.adjusted} adjusted, ${r.unchanged} unchanged, ${r.settings_updated} settings updated`
              + (r.levels_ignored ? `. Levels in the file left as they are for ${plural(r.levels_ignored, 'part')} (only the owner sets levels)` : ''),
            warning: (r, saved) => (r.levels_lowered
              ? `${plural(r.levels_lowered, 'part')} ${saved ? 'got' : 'would get'} a lower low or critical level: `
                + `${r.levels_lowered_parts.join(', ')}${r.levels_lowered > r.levels_lowered_parts.length ? ' and more' : ''}.`
                + (saved ? '' : ' Is the file older than your last level change?')
              : ''),
            onDone: () => notifyChanged('inventory'),
          }),
      }) : null,
      can.levels() ? button('Suggested levels', { iconName: 'sliders', onClick: () => openSuggestedLevels() }) : null,
      button('Export', { iconName: 'download', onClick: () => api.download('/api/inventory/export', 'inventory.xlsx') }),
      can.stockIn() ? button('Stock In', { kind: 'primary', iconName: 'stockIn', onClick: () => openStockIn() }) : null,
    ].filter(Boolean),
  });

  // summary figures
  const figs = h('div', { class: 'grid grid-4' });

  // stock tab
  const search = searchBox('Search part no. or name…', (q) => table.setSearch(q));
  const catSelect = selectBox([{ value: '', label: 'All categories' }], { label: 'Category', onChange: (v) => { category = v; applyFilter(); } });
  const statusSelect = selectBox(
    [
      { value: '', label: 'All stock statuses' }, { value: 'ok', label: 'In stock' }, { value: 'low', label: 'Low' },
      { value: 'critical', label: 'Critical' }, { value: 'out', label: 'Out of stock' }, { value: 'attention', label: 'Needs attention (low, critical, out)' },
    ],
    { label: 'Stock status', value: status, onChange: (v) => { status = v; applyFilter(); } },
  );
  const count = h('span', { class: 'count-pill' });
  const table = dataTable({
    columns: [
      { key: 'part_no', label: 'Part No.', render: (r) => h('div', { class: 'nowrap' },
        h('span', { class: 'cell-main', text: r.part_no }), isTempCode(r.part_no) ? tempNote() : null) },
      { key: 'part_name', label: 'Part Name' },
      { key: 'category', label: 'Category', render: (r) => h('span', { class: 'nowrap', text: r.category }) },
      { key: 'qty_on_hand', label: 'On hand', align: 'num', render: (r) => h('strong', { text: num(r.qty_on_hand) }) },
      { key: 'unit', label: 'Unit' },
      { key: 'min_level', label: 'Low level', align: 'num', render: (r) => (r.min_level ? num(r.min_level) : '—') },
      { key: 'critical_level', label: 'Critical level', align: 'num', render: (r) => (r.critical_level ? num(r.critical_level) : '—') },
      ...(can.seeMoney() ? [
        { key: 'rate', label: 'Rate', align: 'num', render: (r) => money(r.rate) },
        { key: 'value', label: 'Value', align: 'num', render: (r) => money(r.value) },
      ] : []),
      { key: 'stock_status', label: 'Status', render: (r) => stockChip(r.stock_status, r.stock_status_label),
        sortValue: (r) => ({ out: 0, critical: 1, low: 2, ok: 3 })[r.stock_status] },
      {
        key: 'actions',
        label: '',
        render: (r) =>
          h('div', {},
            can.stockIn() ? iconButton('stockIn', 'Stock In', () => openStockIn(r.part_id)) : null,
            iconButton('more', 'More actions', (e) =>
              openPopMenu(e.currentTarget, [
                can.count() ? { label: 'Adjust stock (count)', icon: 'scale', onClick: () => openAdjust(r) } : null,
                can.levels() ? { label: 'Levels & rate', icon: 'sliders', onClick: () => openLevels(r) } : null,
                !can.levels() && can.rate() ? { label: 'Rate', icon: 'sliders', onClick: () => openLevels(r) } : null,
                { label: 'Stock movements', icon: 'history', onClick: () => openHistory(r) },
              ].filter(Boolean)),
            ),
          ),
      },
    ],
    rowKey: (r) => r.part_id,
    searchText: (r) => `${r.part_no} ${r.part_name} ${r.category}`,
    sort: { key: 'part_no', dir: 1 },
    onRowClick: (r) => openHistory(r),
    empty: (q, total) => (total ? emptyState('No parts match', 'Try a different search or filter.') : emptyState('No parts yet', 'Create parts in Part Master first.')),
    footer: !can.seeMoney() ? undefined : (visible) => {
      const value = visible.reduce((s, r) => s + r.value, 0);
      return h('tr', {}, h('td', { colspan: '8', text: `Total value (${plural(visible.length, 'part')} shown)` }), h('td', { class: 'num', text: money(value) }), h('td'), h('td'));
    },
  });
  table.el.addEventListener('table:rendered', (e) => { count.textContent = `${e.detail.count} of ${rows.length} parts`; });

  function applyFilter() {
    table.setFilter((r) =>
      (!category || r.category === category) &&
      (!status || (status === 'attention' ? r.stock_status !== 'ok' : r.stock_status === status)));
  }

  // transactions tab
  const txTable = dataTable({ columns: txnColumns(true), rows: [], sort: null, empty: () => emptyState('No stock movements yet', 'Stock In, production, sales and adjustments will show here.') });
  const txSearch = searchBox('Search part, type, reference…', (q) => txTable.setSearch(q));
  txTable.el.style.maxHeight = '65vh';

  const stockPane = h('div', {}, h('div', { class: 'toolbar' }, search.el, catSelect, statusSelect, h('div', { class: 'spacer' }), count), table.el);
  const txPane = h('div', {}, h('div', { class: 'toolbar' }, txSearch.el, h('div', { class: 'spacer' }), h('span', { class: 'count-pill', text: 'Latest 500 movements' })), txTable.el);
  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const tabDefs = [
    { key: 'stock', label: 'Stock on hand', pane: stockPane },
    { key: 'moves', label: 'Stock movements', pane: txPane },
  ];
  function renderTabs() {
    tabs.replaceChildren(...tabDefs.map((t) => h('button', { class: 'tab', role: 'tab', type: 'button', 'aria-selected': String(tab === t.key), onclick: () => { tab = t.key; renderTabs(); if (t.key === 'moves') loadTx(); } }, t.label)));
    tabDefs.forEach((t) => { t.pane.hidden = tab !== t.key; });
  }
  renderTabs();
  frame.body.append(figs, h('section', { class: 'card' }, tabs, stockPane, txPane));

  function renderFigs() {
    const value = rows.reduce((s, r) => s + r.value, 0);
    const c = { low: 0, critical: 0, out: 0 };
    rows.forEach((r) => { if (c[r.stock_status] !== undefined) c[r.stock_status] += 1; });
    const tile = (label, value2, foot, tone, onClick) => h('div', {
      class: `card kpi clickable ${tone}`,
      onclick: onClick,
      onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick(); } },
      role: 'button',
      tabindex: '0',
      title: 'Show these parts in the list below',
    }, h('div', { class: 'kpi-label', text: label }), h('div', { class: 'kpi-value', text: value2 }), h('div', { class: 'kpi-foot', text: foot }));
    const pick = (s) => () => { status = s; statusSelect.value = s; tab = 'stock'; renderTabs(); applyFilter(); };
    figs.replaceChildren(
      can.seeMoney()
        ? tile('Stock value', money(value), `${plural(rows.length, 'active part')}`, 'kpi-accent', pick(''))
        : tile('Active parts', num(rows.length, 0), 'All parts in stock list', 'kpi-accent', pick('')),
      tile('Low', num(c.low, 0), 'At or below low level', 'kpi-low', pick('low')),
      tile('Critical', num(c.critical, 0), 'At or below critical level', 'kpi-crit', pick('critical')),
      tile('Out of stock', num(c.out, 0), 'Nothing on hand', 'kpi-out', pick('out')),
    );
  }

  async function loadTx() {
    txTable.setRows(await api.get('/api/inventory/transactions?limit=500'));
  }

  async function load() {
    rows = await api.get('/api/inventory');
    const cats = [...new Set(rows.map((r) => r.category).filter(Boolean))].sort();
    catSelect.replaceChildren(h('option', { value: '', text: 'All categories' }), ...cats.map((c) => h('option', { value: c, text: c })));
    catSelect.value = category;
    applyFilter();
    table.setRows(rows);
    renderFigs();
    if (tab === 'moves') loadTx();
  }
  await load();
  return onDataChanged((entity) => { if (['inventory', 'part', 'production', 'sale'].includes(entity)) load(); });
}
