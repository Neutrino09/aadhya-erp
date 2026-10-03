// Sales: simple sale entries in version 1. Quotations, orders and invoices come later.
import { api, notifyChanged } from '../api.js';
import { openDialog } from '../ui/dialog.js';
import { button, emptyState, h, strip } from '../ui/dom.js';
import { buildForm } from '../ui/form.js';
import { date, money, num, plural, todayIso } from '../ui/format.js';
import { onDataChanged, pageFrame, searchBox } from '../ui/page.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';
import { openPartyForm } from './parties.js';

export async function openNewSale() {
  const [parties, stock, items] = await Promise.all([api.get('/api/parties'), api.get('/api/inventory'), api.get('/api/items')]);
  const itemParts = new Set(items.map((i) => i.part_id));
  const partyOptions = parties
    .filter((p) => p.status === 'Active')
    .sort((a, b) => (a.party_type.includes('Customer') ? -1 : 1) - (b.party_type.includes('Customer') ? -1 : 1))
    .map((p) => ({ value: p.id, code: p.party_code, label: p.party_name, meta: p.party_type }));
  const byPart = new Map(stock.map((r) => [r.part_id, r]));
  const partOptions = stock
    .filter((r) => r.part_status === 'Active')
    .sort((a, b) => (itemParts.has(b.part_id) ? 1 : 0) - (itemParts.has(a.part_id) ? 1 : 0))
    .map((r) => ({ value: r.part_id, code: r.part_no, label: r.part_name, meta: `${num(r.qty_on_hand)} ${r.unit} in stock` }));

  const info = h('div', { class: 'field-hint' });
  const amount = h('input', { class: 'input', readonly: true, tabindex: '-1', value: money(0) });
  const form = buildForm([
    { key: 'doc_date', label: 'Date', type: 'date', required: true, value: todayIso() },
    { key: 'reference', label: 'Invoice / reference no.', maxlength: 120, placeholder: 'e.g. INV/26-27/001' },
    { key: 'party_id', label: 'Party', type: 'combo', required: true, options: partyOptions, span: 2, placeholder: 'Search party code or name' },
    { key: 'part_id', label: 'Item sold', type: 'combo', required: true, options: partOptions, span: 2,
      placeholder: 'Search part no. or name', onChange: (id) => showInfo(id) },
    { key: 'qty', label: 'Quantity', type: 'number', required: true, min: 0, onInput: update,
      validate: (v) => (v !== null && v <= 0 ? 'Quantity must be greater than 0' : '') },
    { key: 'rate', label: 'Rate per unit (₹)', type: 'number', required: true, min: 0, onInput: update },
    { key: 'note', label: 'Note', type: 'textarea', span: 2 },
  ]);
  function showInfo(id) {
    const r = byPart.get(id);
    info.textContent = r ? `Available: ${num(r.qty_on_hand)} ${r.unit}` : '';
  }
  function update() {
    amount.value = money(Number(form.get('qty') || 0) * Number(form.get('rate') || 0));
  }
  const msg = h('div');
  const dlg = openDialog({
    title: 'New Sale',
    subtitle: 'Finished stock goes down by the quantity sold',
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      !partyOptions.length ? strip('info', 'No active parties yet. Create the customer first.') : null,
      msg, form.el,
      h('div', { class: 'form-grid' }, h('div', { class: 'field' }, h('label', { class: 'field-label', text: 'Amount (Qty × Rate)' }), amount), h('div', { class: 'field', style: { justifyContent: 'flex-end' } }, info))),
    left: button('Create party', { kind: 'ghost', iconName: 'plus', onClick: () => { dlg.close(); openPartyForm(); } }),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Save Sale', { kind: 'primary', onClick: save })],
  });
  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    dlg.setBusy(true);
    try {
      const sale = await api.post('/api/sales', {
        doc_date: v.doc_date, party_id: v.party_id, part_id: v.part_id, qty: v.qty, rate: v.rate, reference: v.reference, note: v.note,
      });
      dlg.close();
      toast(`${sale.number} saved: ${money(sale.amount)} to ${sale.party_name}`);
      notifyChanged('sale');
    } catch (err) {
      dlg.setBusy(false);
      const s = err.data?.shortages?.[0];
      msg.replaceChildren(strip('error', s ? `Insufficient Stock: ${s.part_no} has ${num(s.available)} ${s.unit}, the sale needs ${num(s.required)}.` : err.message));
    }
  }
}

export async function render(root) {
  let sales = [];
  const frame = pageFrame(root, {
    crumbs: 'Sales',
    title: 'Sales',
    subtitle: 'Record what is sold. Quotations, orders and invoices will be added here later.',
    actions: [button('New Sale', { kind: 'primary', iconName: 'plus', onClick: () => openNewSale() })],
  });

  const figs = h('div', { class: 'grid grid-4' });
  const search = searchBox('Search sale no., party, item, reference…', (q) => table.setSearch(q));
  const count = h('span', { class: 'count-pill' });
  const table = dataTable({
    columns: [
      { key: 'number', label: 'Sale No.', render: (s) => h('span', { class: 'cell-main nowrap', text: s.number }), sortValue: (s) => s.id },
      { key: 'doc_date', label: 'Date', render: (s) => h('span', { class: 'nowrap', text: date(s.doc_date) }) },
      { key: 'party_name', label: 'Party', render: (s) => h('div', {}, h('div', { text: s.party_name }), h('div', { class: 'cell-sub', text: s.party_code })) },
      { key: 'part_no', label: 'Item', render: (s) => h('div', {}, h('div', { class: 'cell-main nowrap', text: s.part_no }), h('div', { class: 'cell-sub', text: s.part_name })) },
      { key: 'qty', label: 'Qty', align: 'num', render: (s) => `${num(s.qty)} ${s.unit}` },
      { key: 'rate', label: 'Rate', align: 'num', render: (s) => money(s.rate) },
      { key: 'amount', label: 'Amount', align: 'num', render: (s) => h('strong', { text: money(s.amount) }) },
      { key: 'reference', label: 'Reference' },
    ],
    rows: [],
    sort: { key: 'number', dir: -1 },
    searchText: (s) => `${s.number} ${s.party_name} ${s.party_code} ${s.part_no} ${s.part_name} ${s.reference} ${s.note}`,
    empty: (q, total) =>
      total
        ? emptyState('No sales match', 'Try a different search.')
        : emptyState('No sales yet', 'Record a sale to see it here and on the dashboard.', button('New Sale', { kind: 'primary', iconName: 'plus', onClick: () => openNewSale() })),
    footer: (visible) => h('tr', {}, h('td', { colspan: '6', text: `Total (${plural(visible.length, 'sale')} shown)` }),
      h('td', { class: 'num', text: money(visible.reduce((s, x) => s + x.amount, 0)) }), h('td')),
  });
  table.el.addEventListener('table:rendered', (e) => { count.textContent = `${e.detail.count} of ${sales.length} sales`; });

  const planned = ['Quotations', 'Sales Orders', 'Invoices', 'Customer History'];
  const tabs = h('div', { class: 'tabs', role: 'tablist' },
    h('button', { class: 'tab', role: 'tab', type: 'button', 'aria-selected': 'true' }, 'Sales entries'),
    planned.map((p) => h('button', { class: 'tab', role: 'tab', type: 'button', disabled: true, title: 'Planned for a later version' }, p, h('span', { class: 'soon', text: 'Later' }))));

  frame.body.append(figs, h('section', { class: 'card' }, tabs, h('div', { class: 'toolbar' }, search.el, h('div', { class: 'spacer' }), count), table.el));

  function renderFigs() {
    const total = sales.reduce((s, x) => s + x.amount, 0);
    const month = todayIso().slice(0, 7);
    const monthTotal = sales.filter((s) => s.doc_date.startsWith(month)).reduce((s, x) => s + x.amount, 0);
    const qty = sales.filter((s) => s.doc_date.startsWith(month)).reduce((s, x) => s + x.qty, 0);
    const tile = (label, value, foot) => h('div', { class: 'card kpi' }, h('div', { class: 'kpi-label', text: label }), h('div', { class: 'kpi-value', text: value }), h('div', { class: 'kpi-foot', text: foot }));
    figs.replaceChildren(
      tile('Total sales', money(total), plural(sales.length, 'sale entry', 'sale entries')),
      tile('This month', money(monthTotal), new Date().toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })),
      tile('Units sold this month', num(qty), 'All items'),
      tile('Customers billed', num(new Set(sales.map((s) => s.party_id)).size, 0), 'Parties with at least one sale'),
    );
  }

  async function load() {
    sales = await api.get('/api/sales');
    table.setRows(sales);
    renderFigs();
  }
  await load();
  return onDataChanged((entity) => { if (['sale', 'party'].includes(entity)) load(); });
}
