// Inventory → Production Planning: record a finished set (e.g. LH + RH) or a single item, check the components, confirm.
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { combobox } from '../ui/combobox.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { button, emptyState, h, iconButton, statusChip, strip } from '../ui/dom.js';
import { date, dateTime, num, plural, todayIso } from '../ui/format.js';
import { card, onDataChanged, pageFrame } from '../ui/page.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';

const MODE_KEY = 'aadhya.production.mode';

function savedMode() {
  try { return localStorage.getItem(MODE_KEY); } catch { return null; }
}
function saveMode(mode) {
  try { localStorage.setItem(MODE_KEY, mode); } catch { /* private window: just don't remember */ }
}

const setContents = (s) => s.lines.map((l) => `${num(l.qty)} × ${l.item_code}`).join(' + ');

async function openProductionView(id) {
  const o = await api.get(`/api/production/${id}`);
  const table = dataTable({
    columns: [
      { key: 'part_no', label: 'Part No.', render: (l) => h('span', { class: 'cell-main nowrap', text: l.part_no }) },
      { key: 'part_name', label: 'Component' },
      { key: 'qty_per', label: 'Qty / item', align: 'num', render: (l) => num(l.qty_per, 4) },
      { key: 'required', label: 'Consumed', align: 'num', render: (l) => `${num(l.required)} ${l.unit}` },
      { key: 'available_before', label: 'Stock before', align: 'num', render: (l) => num(l.available_before) },
      { key: 'balance_after', label: 'Stock after', align: 'num', render: (l) => num(l.balance_after) },
    ],
    rows: o.lines,
    rowKey: (l) => l.part_id,
  });
  const setNote = o.set_code ? ` · part of ${num(o.set_count)} × ${o.set_code}` : '';
  const dlg = openDialog({
    title: `${o.number} · ${o.item_code}`,
    subtitle: `${num(o.qty)} × ${o.item_name} · ${date(o.doc_date)}${setNote}${o.note ? ` · ${o.note}` : ''}`,
    size: 'xwide',
    body: h('div', { class: 'card', style: { boxShadow: 'none' } }, h('div', { style: { maxHeight: '60vh', overflow: 'auto' } }, table.el)),
    actions: [button('Close', { onClick: () => dlg.close() })],
  });
}

// ---------- Sets: create and change which items make up a set ----------

function openSetForm(existing, items, onSaved) {
  const code = h('input', { class: 'input', maxlength: '40', placeholder: 'e.g. T2-SET', value: existing?.code || '' });
  const name = h('input', { class: 'input', maxlength: '200', placeholder: 'e.g. T2 hatrack set (LH + RH)', value: existing?.name || '' });
  const notes = h('input', { class: 'input', maxlength: '2000', placeholder: 'Optional', value: existing?.notes || '' });
  const plan = h('input', { class: 'input', type: 'number', min: '0', step: 'any', inputmode: 'decimal', placeholder: 'e.g. 300',
    value: existing && Number(existing.monthly_plan) > 0 ? String(existing.monthly_plan) : '' });
  const rowsBox = h('div', { class: 'set-lines' });
  const error = h('div');

  const usable = (current) => items.filter((i) => i.status === 'Active' || i.id === current);
  function addRow(line) {
    const select = h('select', { class: 'select', 'aria-label': 'Item' },
      h('option', { value: '', text: 'Choose an item' }),
      usable(line?.item_id).map((i) => h('option', { value: String(i.id), text: `${i.item_code} — ${i.item_name}` })));
    if (line) select.value = String(line.item_id);
    const qty = h('input', { class: 'input', type: 'number', min: '0', step: 'any', value: line ? String(line.qty) : '1', 'aria-label': 'Quantity per set', inputmode: 'decimal' });
    const row = h('div', { class: 'set-line' }, select, qty, iconButton('trash', 'Remove this item', () => row.remove()));
    rowsBox.append(row);
  }
  (existing?.lines?.length ? existing.lines : [null]).forEach(addRow);

  const field = (label, control, req, hint) => h('div', { class: 'field' },
    h('label', { class: 'field-label' }, label, req ? h('span', { class: 'req', text: '*' }) : null), control,
    hint ? h('div', { class: 'field-hint', text: hint }) : null);

  const dlg = openDialog({
    title: existing ? `Edit set ${existing.code}` : 'New set',
    subtitle: 'Items that are built together, e.g. one bus takes 1 LH + 1 RH hatrack',
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
      h('div', { class: 'form-grid' }, field('Set code', code, true), field('Set name', name, true)),
      h('div', { class: 'form-grid' }, field('Notes', notes),
        field('Sets a month', plan, false, 'Planned production. Used for the suggested stock levels. Empty = no plan.')),
      h('div', { class: 'field' },
        h('div', { class: 'field-label' }, 'Items in one set', h('span', { class: 'req', text: '*' })),
        h('div', { class: 'set-line set-line-head' }, h('span', { text: 'Item' }), h('span', { text: 'Qty per set' }), h('span')),
        rowsBox,
        h('div', {}, button('Add item', { iconName: 'plus', onClick: () => addRow(null) }))),
      existing?.used ? strip('info', 'Changing the items only affects sets recorded from now on. Production already recorded stays as it was.') : null,
      error),
    actions: [
      button('Cancel', { onClick: () => dlg.close() }),
      button(existing ? 'Save' : 'Create set', { kind: 'primary', onClick: save }),
    ],
  });

  async function save() {
    const lines = [...rowsBox.querySelectorAll('.set-line')].map((row) => {
      const [sel, qty] = row.querySelectorAll('select, input');
      return { item_id: Number(sel.value), qty: Number(qty.value) };
    });
    if (lines.some((l) => !l.item_id)) return error.replaceChildren(strip('error', 'Choose an item on every row, or remove the empty row.'));
    if (lines.some((l) => !(l.qty > 0))) return error.replaceChildren(strip('error', 'Every quantity per set must be greater than 0.'));
    const monthlyPlan = plan.value.trim() === '' ? 0 : Number(plan.value);
    if (!(monthlyPlan >= 0)) return error.replaceChildren(strip('error', 'Sets a month must be a number, 0 or more.'));
    const body = { code: code.value.trim(), name: name.value.trim(), notes: notes.value.trim(), lines, monthly_plan: monthlyPlan };
    dlg.setBusy(true);
    try {
      const saved = existing ? await api.put(`/api/sets/${existing.id}`, body) : await api.post('/api/sets', body);
      toast(existing ? `Set ${saved.code} saved` : `Set ${saved.code} created`);
      dlg.close();
      notifyChanged('set');
      onSaved?.(saved);
    } catch (err) {
      error.replaceChildren(strip('error', err.message));
    } finally {
      dlg.setBusy(false);
    }
  }
}

export async function openSetsDialog() {
  const [sets, allItems] = await Promise.all([api.get('/api/sets'), api.get('/api/items')]);
  const list = dataTable({
    columns: [
      { key: 'code', label: 'Set', render: (s) => h('div', {}, h('div', { class: 'cell-main nowrap', text: s.code }), h('div', { class: 'cell-sub', text: s.name })) },
      { key: 'contents', label: 'Items in one set', render: (s) => setContents(s), sortValue: (s) => setContents(s) },
      { key: 'monthly_plan', label: 'Sets a month', align: 'num', render: (s) => (Number(s.monthly_plan) > 0 ? num(s.monthly_plan) : '—') },
      { key: 'status', label: 'Status', render: (s) => statusChip(s.status) },
      {
        key: 'actions', label: '',
        render: (s) => h('div', {},
          iconButton('edit', `Edit ${s.code}`, () => openSetForm(s, allItems, reload)),
          iconButton('power', s.status === 'Active' ? `Make ${s.code} inactive` : `Make ${s.code} active`, () => toggle(s)),
          s.used ? null : iconButton('trash', `Delete ${s.code}`, () => remove(s))),
      },
    ],
    rows: sets,
    empty: () => emptyState('No sets yet', 'Create one, e.g. 1 × LH + 1 × RH hatrack for one bus.'),
  });
  const message = h('div');
  const dlg = openDialog({
    title: 'Sets',
    subtitle: 'Recording a set posts production of every item in it, in one go',
    size: 'wide',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, message, h('div', { class: 'card', style: { boxShadow: 'none' } }, list.el)),
    left: button('New set', { kind: 'primary', iconName: 'plus', onClick: () => openSetForm(null, allItems, reload) }),
    actions: [button('Close', { onClick: () => dlg.close() })],
  });

  async function reload() {
    list.setRows(await api.get('/api/sets'));
  }
  async function toggle(s) {
    try {
      await api.post(`/api/sets/${s.id}/status`, { status: s.status === 'Active' ? 'Inactive' : 'Active' });
      notifyChanged('set');
      await reload();
    } catch (err) { message.replaceChildren(strip('error', err.message)); }
  }
  async function remove(s) {
    const ok = await confirmDialog({ title: `Delete set ${s.code}?`, message: 'The items themselves are not changed.', confirmLabel: 'Delete', tone: 'danger' });
    if (!ok) return;
    try {
      await api.del(`/api/sets/${s.id}`);
      notifyChanged('set');
      await reload();
    } catch (err) { message.replaceChildren(strip('error', err.message)); }
  }
  return dlg;
}

// ---------- The page ----------

export async function render(root) {
  let items = [];
  let sets = [];
  let check = null;
  let checking = 0;
  let mode = savedMode() === 'item' ? 'item' : 'set';
  // Floor and the owner record production; Accounts reads the history and keeps the sets (master data).
  const canRecord = session.is('owner', 'floor');
  const canManageSets = session.is('owner', 'accounts');

  const frame = pageFrame(root, {
    crumbs: 'Inventory',
    title: 'Production Planning',
    subtitle: canRecord
      ? 'Record what was built, check the components, then confirm to update stock.'
      : 'What was produced, and from which components.',
    actions: canManageSets ? [button('Sets', { iconName: 'layers', onClick: () => openSetsDialog() })] : [],
  });

  const setBox = combobox({ placeholder: 'Search set', onChange: () => runCheck() });
  const itemBox = combobox({ placeholder: 'Search item code or name', onChange: () => runCheck() });
  const qty = h('input', { class: 'input', type: 'number', min: '1', step: '1', value: '1', inputmode: 'numeric' });
  const docDate = h('input', { class: 'input', type: 'date', value: todayIso() });
  const note = h('input', { class: 'input', maxlength: '200', placeholder: 'e.g. Shift 1, FML plan week 40' });
  let timer;
  qty.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(runCheck, 300); });

  const field = (label, control, req) => h('div', { class: 'field' }, h('label', { class: 'field-label' }, label, req ? h('span', { class: 'req', text: '*' }) : null), control);
  const whatLabel = h('span', { text: 'Set' });
  const qtyLabel = h('span', { text: 'Number of sets' });
  const whatSlot = h('div', {});
  const formRow = h('div', { class: 'prod-form' },
    h('div', { class: 'field' }, h('label', { class: 'field-label' }, whatLabel, h('span', { class: 'req', text: '*' })), whatSlot),
    h('div', { class: 'field' }, h('label', { class: 'field-label' }, qtyLabel, h('span', { class: 'req', text: '*' })), qty),
    field('Date', docDate, true), field('Note', note));

  const message = h('div');
  const confirmBtn = button('Record set', { kind: 'primary', iconName: 'factory', onClick: confirm, disabled: true });

  const tabSet = h('button', { class: 'tab', role: 'tab', type: 'button', onClick: () => switchMode('set') }, 'Record a set');
  const tabItem = h('button', { class: 'tab', role: 'tab', type: 'button', onClick: () => switchMode('item') }, 'Single item');
  const tabs = h('div', { class: 'tabs', role: 'tablist' }, tabSet, tabItem);

  const columns = (perLabel) => [
    { key: 'sr_no', label: 'Sr. No.', align: 'num' },
    { key: 'part_no', label: 'Part No.', render: (r) => h('span', { class: 'cell-main nowrap', text: r.part_no }) },
    { key: 'component_name', label: 'Component' },
    { key: 'unit', label: 'Unit' },
    { key: 'qty_per', label: perLabel, align: 'num', render: (r) => num(r.qty_per, 4) },
    { key: 'required', label: 'Required', align: 'num', render: (r) => h('strong', { text: num(r.required) }) },
    { key: 'available', label: 'Available', align: 'num', render: (r) => num(r.available) },
    { key: 'balance_after', label: 'After production', align: 'num', render: (r) => h('span', { class: r.ok ? '' : 'qty-out', text: num(r.balance_after) }) },
    { key: 'ok', label: 'Status', render: (r) => h('span', { class: `chip ${r.ok ? 'ok' : 'out'}` }, r.ok ? 'Available' : `Short by ${num(-r.balance_after)}`),
      sortValue: (r) => (r.ok ? 1 : 0) },
  ];
  const reqTable = dataTable({
    columns: columns('Qty / set'),
    rows: [],
    rowKey: (r) => r.part_id,
    rowClass: (r) => (r.ok ? '' : 'row-short'),
    sort: { key: 'sr_no', dir: 1 },
    dense: true,
    empty: () => emptyState(mode === 'set' ? 'Choose a set' : 'Choose an item', 'Its components and stock will appear here.'),
  });

  const history = dataTable({
    columns: [
      { key: 'number', label: 'Production No.', render: (o) => h('span', { class: 'cell-main', text: o.number }), sortValue: (o) => o.id },
      { key: 'doc_date', label: 'Date', render: (o) => h('span', { class: 'nowrap', text: date(o.doc_date) }) },
      { key: 'item_code', label: 'Item', render: (o) => h('div', {}, h('div', { class: 'cell-main nowrap', text: o.item_code }), h('div', { class: 'cell-sub', text: o.item_name })) },
      { key: 'qty', label: 'Qty', align: 'num', render: (o) => `${num(o.qty)} ${o.unit}` },
      { key: 'set_code', label: 'Set', render: (o) => (o.set_code ? h('span', { class: 'nowrap', text: `${num(o.set_count)} × ${o.set_code}` }) : '') },
      { key: 'component_count', label: 'Components', align: 'num' },
      { key: 'note', label: 'Note' },
      { key: 'created_at', label: 'Posted', render: (o) => h('span', { class: 'nowrap', text: dateTime(o.created_at) }) },
    ],
    rows: [],
    sort: { key: 'number', dir: -1 },
    onRowClick: (o) => openProductionView(o.id),
    empty: () => emptyState('No production posted yet', 'Recorded sets and production runs will be listed here.'),
  });

  frame.body.append(...[
    canRecord ? h('section', { class: 'card' }, tabs,
      h('div', { class: 'card-body', style: { paddingTop: '14px' } },
        h('div', { style: { display: 'flex', flexDirection: 'column', gap: '14px' } }, formRow, message))) : null,
    canRecord ? h('section', { class: 'card' },
      h('div', { class: 'card-head' }, h('h2', { class: 'card-title', text: 'Required components' }), h('div', { class: 'spacer' }), confirmBtn),
      reqTable.el) : null,
    card({ title: 'Production history', subtitle: 'Click a row to see what it consumed', flush: true, body: history.el }),
  ].filter(Boolean));

  function showMode() {
    tabSet.setAttribute('aria-selected', String(mode === 'set'));
    tabItem.setAttribute('aria-selected', String(mode === 'item'));
    whatLabel.textContent = mode === 'set' ? 'Set' : 'Item';
    qtyLabel.textContent = mode === 'set' ? 'Number of sets' : 'Production quantity';
    whatSlot.replaceChildren(mode === 'set' ? setBox.el : itemBox.el);
    confirmBtn.replaceChildren(...button(mode === 'set' ? 'Record set' : 'Confirm production', { iconName: 'factory' }).childNodes);
    reqTable.setColumns(columns(mode === 'set' ? 'Qty / set' : 'Qty / item'));
  }

  function switchMode(next) {
    if (next === mode) return;
    mode = next;
    saveMode(mode);
    showMode();
    runCheck();
  }

  function clearCheck(msg) {
    message.replaceChildren(...(msg ? [msg] : []));
    reqTable.setRows([]);
  }

  async function runCheck() {
    const q = Number(qty.value);
    confirmBtn.disabled = true;
    check = null;
    const ticket = ++checking;
    if (mode === 'set') {
      const setId = setBox.value;
      if (!sets.length) return clearCheck(strip('info', 'No active sets yet. Click Sets (top right) to create one, e.g. 1 × LH + 1 × RH hatrack.'));
      if (!setId) return clearCheck(null);
      if (!(q > 0)) return clearCheck(strip('error', 'Enter a number of sets greater than 0.'));
    } else {
      if (!itemBox.value) return clearCheck(items.length ? null : strip('info', 'No active items yet. Create one in Masters → Bill of Material first (ask the office if you cannot open it).'));
      if (!(q > 0)) return clearCheck(strip('error', 'Enter a production quantity greater than 0.'));
    }
    reqTable.el.classList.add('loading');
    try {
      const res = mode === 'set'
        ? await api.post(`/api/sets/${setBox.value}/check`, { count: q })
        : await api.post('/api/production/check', { item_id: itemBox.value, qty: q });
      if (ticket !== checking) return;
      check = { ...res, mode };
      reqTable.setRows(mode === 'set' ? res.rows.map((r) => ({ ...r, qty_per: r.qty_per_set })) : res.rows);
      const what = mode === 'set' ? `${num(q)} × ${res.set_code} (${res.items.map((i) => `${num(i.qty)} × ${i.item_code}`).join(' + ')})` : `${num(q)} × ${res.item_code}`;
      if (res.ok) {
        const adds = mode === 'set' ? res.items.map((i) => `${num(i.qty)} ${i.unit} of ${i.item_code}`).join(' and ') : `${num(q)} ${res.unit} of ${res.item_code}`;
        message.replaceChildren(strip('success', `All ${plural(res.rows.length, 'component')} are in stock for ${what}. Confirming will consume them and add ${adds} to stock.`));
        confirmBtn.disabled = false;
      } else {
        const short = res.rows.filter((r) => !r.ok);
        const named = short.slice(0, 3).map((r) => `${r.component_name} (${r.part_no}): need ${num(r.required)}, have ${num(r.available)}`);
        if (short.length > 3) named.push(`and ${plural(short.length - 3, 'more part')} (marked below)`);
        message.replaceChildren(strip('error', `Insufficient Stock: ${plural(res.short_count, 'component')} short for ${what}. Receive the missing stock or lower the ${mode === 'set' ? 'number of sets' : 'quantity'}.`,
          h('ul', { class: 'short-list' }, named.map((t) => h('li', { text: t })))));
      }
    } catch (err) {
      if (ticket !== checking) return;
      clearCheck(strip('error', err.message));
    } finally {
      reqTable.el.classList.remove('loading');
    }
  }

  function shortageList(err) {
    return h('ul', {}, err.data.shortages.map((s) => h('li', { text: `${s.part_no} ${s.part_name}: need ${num(s.required)}, have ${num(s.available)}` })));
  }

  async function confirm() {
    if (!check || !check.ok || check.mode !== mode) return;
    const q = Number(qty.value);
    if (mode === 'set') {
      const itemsText = check.items.map((i) => `${num(i.qty)} × ${i.item_code}`).join(' and ');
      const ok = await confirmDialog({
        title: `Record ${num(q)} × ${check.set_code}?`,
        message: `This posts production of ${itemsText} together (one production number each). It consumes ${plural(check.rows.length, 'component')} from stock and adds the finished items. It can’t be undone from here; use stock adjustments to correct mistakes.`,
        confirmLabel: 'Record set',
      });
      if (!ok) return;
      confirmBtn.disabled = true;
      try {
        const res = await api.post(`/api/sets/${check.set_id}/record`, { count: q, doc_date: docDate.value || null, note: note.value.trim() });
        toast(`${num(q)} × ${res.set_code} recorded: ${res.orders.map((o) => o.number).join(', ')}`);
        note.value = '';
        notifyChanged('production');
      } catch (err) {
        message.replaceChildren(err.data?.shortages ? strip('error', 'Insufficient Stock. Someone used these parts in the meantime:', shortageList(err)) : strip('error', err.message));
        runCheck();
      }
      return;
    }
    const ok = await confirmDialog({
      title: `Post production of ${num(q)} × ${check.item_code}?`,
      message: `This consumes ${plural(check.rows.length, 'component')} from stock and adds ${num(q)} ${check.unit} of ${check.item_code} (${check.item_name}). It can’t be undone from here; use stock adjustments to correct mistakes.`,
      confirmLabel: 'Confirm production',
    });
    if (!ok) return;
    confirmBtn.disabled = true;
    try {
      const order = await api.post('/api/production', { item_id: check.item_id, qty: q, doc_date: docDate.value || null, note: note.value.trim() });
      toast(`${order.number} posted: ${num(order.qty)} × ${order.item_code}`, { action: { label: 'View', onClick: () => openProductionView(order.id) } });
      note.value = '';
      notifyChanged('production');
    } catch (err) {
      message.replaceChildren(err.data?.shortages ? strip('error', 'Insufficient Stock. Someone used these parts in the meantime:', shortageList(err)) : strip('error', err.message));
      runCheck();
    }
  }

  async function load() {
    const [list, setList, hist] = await Promise.all([api.get('/api/items'), api.get('/api/sets'), api.get('/api/production?limit=200')]);
    items = list.filter((i) => i.status === 'Active');
    sets = setList.filter((s) => s.status === 'Active');
    itemBox.setOptions(items.map((i) => ({ value: i.id, code: i.item_code, label: i.item_name, meta: plural(i.line_count, 'component') })));
    setBox.setOptions(sets.map((s) => ({ value: s.id, code: s.code, label: s.name, meta: setContents(s) })));
    if (itemBox.value && !items.some((i) => i.id === itemBox.value)) itemBox.value = null;
    if (setBox.value && !sets.some((s) => s.id === setBox.value)) setBox.value = null;
    if (!itemBox.value && items.length) itemBox.value = items[0].id;
    if (!setBox.value && sets.length) setBox.value = sets[0].id;
    history.setRows(hist);
    if (canRecord) await runCheck();
  }

  showMode();
  await load();
  return onDataChanged((entity) => { if (['inventory', 'item', 'production', 'sale', 'part', 'set'].includes(entity)) load(); });
}
