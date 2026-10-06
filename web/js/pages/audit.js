// Audit trail (owner only): who did what, and when. Read-only.
import { api } from '../api.js';
import { openDialog } from '../ui/dialog.js';
import { button, emptyState, h } from '../ui/dom.js';
import { dateTime, todayIso } from '../ui/format.js';
import { card, onDataChanged, pageFrame, searchBox, selectBox } from '../ui/page.js';
import { dataTable } from '../ui/table.js';

const ROLE_LABELS = { owner: 'Owner', accounts: 'Accounts', floor: 'Floor', viewer: 'Viewer' };
const PAGE = 100;

function detailValue(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value) && value.length === 2 && !value.some((v) => typeof v === 'object' && v !== null)) {
    return `${detailValue(value[0])} → ${detailValue(value[1])}`;
  }
  if (Array.isArray(value)) return value.map((v) => (typeof v === 'object' ? JSON.stringify(v) : String(v))).join(', ');
  if (typeof value === 'object') return Object.entries(value).map(([k, v]) => `${k}: ${detailValue(v)}`).join('; ');
  return String(value);
}

function openEntry(e) {
  const pairs = [
    ['When', dateTime(e.at)],
    ['Who', `${e.username}${e.role ? ` (${ROLE_LABELS[e.role] || e.role})` : ''}`],
    ['Area', e.area_label],
    ['What', e.summary],
    ...Object.entries(e.details || {}).map(([k, v]) => [k.replace(/_/g, ' '), detailValue(v)]),
    ['From address', e.ip || '—'],
  ];
  const dlg = openDialog({
    title: e.area_label,
    subtitle: dateTime(e.at),
    size: 'wide',
    body: h('dl', { class: 'dl' }, pairs.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
    actions: [button('Close', { onClick: () => dlg.close() })],
  });
}

export async function render(root) {
  const filters = { user_id: '', area: '', date_from: '', date_to: '', q: '' };
  let entries = [];
  let more = false;

  const frame = pageFrame(root, {
    crumbs: 'Owner',
    title: 'Audit trail',
    subtitle: 'Who did what, and when. Nothing here can be changed or deleted.',
  });

  const [users, first] = await Promise.all([api.get('/api/users'), api.get(`/api/audit?limit=${PAGE}`)]);
  const userSelect = selectBox(
    [{ value: '', label: 'Everyone' }, ...users.map((u) => ({ value: String(u.id), label: `${u.full_name} (${u.username})` }))],
    { label: 'Person', onChange: (v) => { filters.user_id = v; load(); } },
  );
  const areaSelect = selectBox(
    [{ value: '', label: 'All areas' }, ...Object.entries(first.areas).map(([value, label]) => ({ value, label }))],
    { label: 'Area', onChange: (v) => { filters.area = v; load(); } },
  );
  const dateInput = (key, label) => {
    const input = h('input', { class: 'input', type: 'date', 'aria-label': label, title: label, max: todayIso() });
    input.addEventListener('change', () => { filters[key] = input.value; load(); });
    return input;
  };
  let searchTimer;
  const search = searchBox('Search what happened or who…', (q) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { filters.q = q.trim(); load(); }, 300);
  });
  const count = h('span', { class: 'count-pill' });
  const moreBtn = button('Show older', { iconName: 'history', onClick: () => load(true) });

  const table = dataTable({
    columns: [
      { key: 'at', label: 'When', sortValue: (e) => e.id, render: (e) => h('span', { class: 'nowrap', text: dateTime(e.at) }) },
      {
        key: 'username', label: 'Who',
        render: (e) => h('div', {}, h('div', { class: 'cell-main nowrap', text: e.username }),
          e.role ? h('div', { class: 'cell-sub', text: ROLE_LABELS[e.role] || e.role }) : null),
      },
      { key: 'area_label', label: 'Area', render: (e) => h('span', { class: 'nowrap', text: e.area_label }) },
      { key: 'summary', label: 'What happened', render: (e) => h('div', { text: e.summary }) },
    ],
    rows: [],
    sort: { key: 'at', dir: -1 },
    onRowClick: (e) => openEntry(e),
    searchText: () => '',  // the search runs on the server, over the whole trail
    empty: () => emptyState('Nothing recorded for this choice', 'Try another person, area or date.'),
  });

  frame.body.append(card({
    flush: true,
    body: h('div', {},
      h('div', { class: 'toolbar' }, search.el, userSelect, areaSelect,
        dateInput('date_from', 'From date'), dateInput('date_to', 'To date'), h('div', { class: 'spacer' }), count),
      table.el,
      h('div', { class: 'toolbar' }, moreBtn)),
  }));

  function query(older) {
    const params = new URLSearchParams({ limit: String(PAGE) });
    for (const [k, v] of Object.entries(filters)) if (v) params.set(k, v);
    if (older && entries.length) params.set('before_id', String(entries[entries.length - 1].id));
    return `/api/audit?${params}`;
  }

  function show(page, older) {
    entries = older ? [...entries, ...page.entries] : page.entries;
    more = page.more;
    table.setRows(entries);
    moreBtn.hidden = !more;
    count.textContent = `${entries.length}${more ? '+' : ''} entries`;
  }

  let ticket = 0;
  async function load(older = false) {
    // Answers can arrive out of order (setting From date, then To date, sends two requests; the bigger answer is
    // slower): only the newest request's answer is shown, like the production check does.
    const mine = ++ticket;
    if (!older) moreBtn.hidden = true;  // "Show older" belongs to the list being replaced: back when the new one is in
    const page = await api.get(query(older));
    if (mine === ticket) show(page, older);
  }

  show(first, false);
  return onDataChanged(() => load());  // something changed somewhere: show the newest again
}
