// Module → Party Master and New → Party Create.
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { store } from '../store.js';
import { openColumnsDialog } from '../ui/columns.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { button, emptyState, h, iconButton, statusChip, strip } from '../ui/dom.js';
import { buildForm, extraFields } from '../ui/form.js';
import { num } from '../ui/format.js';
import { openImportDialog } from '../ui/importer.js';
import { card, onDataChanged, pageFrame, searchBox, selectBox } from '../ui/page.js';
import { openPopMenu } from '../ui/popmenu.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';

export async function openPartyForm(party = null) {
  const [meta, defs] = await Promise.all([store.meta(), store.fields('party')]);
  const form = buildForm(
    [
      { key: 'party_code', label: 'Party Code', required: true, maxlength: 40, placeholder: 'e.g. FML', hint: 'Must be unique.' },
      { key: 'party_name', label: 'Party Name', required: true, maxlength: 200, placeholder: 'e.g. Force Motors Ltd' },
      { key: 'party_type', label: 'Party Type', type: 'select', required: true, options: meta.party_types, placeholder: 'Choose type' },
      { key: 'contact_person', label: 'Contact Person', maxlength: 120 },
      { key: 'phone', label: 'Phone Number', maxlength: 40, placeholder: 'e.g. +91 98765 43210' },
      {
        key: 'email', label: 'Email', maxlength: 160, placeholder: 'name@company.com',
        validate: (v) => (v && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v) ? 'Email doesn’t look right' : ''),
      },
      ...extraFields(defs),
    ],
    party || {},
  );
  const msg = h('div');
  const dlg = openDialog({
    title: party ? `Edit party ${party.party_code}` : 'Create Party',
    subtitle: party ? party.party_name : 'Add a customer, supplier or other business party',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button(party ? 'Save' : 'Create Party', { kind: 'primary', onClick: save })],
  });
  form.el.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); save(); } });

  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    const body = {
      party_code: v.party_code, party_name: v.party_name, party_type: v.party_type, contact_person: v.contact_person,
      phone: v.phone, email: v.email, status: party ? party.status : 'Active', extra: v.extra,
    };
    dlg.setBusy(true);
    try {
      const saved = party ? await api.put(`/api/parties/${party.id}`, body) : await api.post('/api/parties', body);
      dlg.close();
      const onMaster = location.hash.startsWith('#/parties');
      toast(party ? `Party ${saved.party_code} saved` : `Party ${saved.party_code} created`, {
        action: !party && !onMaster ? { label: 'Open Party Master', onClick: () => { location.hash = '#/parties'; } } : null,
      });
      notifyChanged('party');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
      if (err.status === 409) form.setError('party_code', err.message);
    }
  }
}

async function setStatus(party, status) {
  if (status === 'Inactive') {
    const ok = await confirmDialog({
      title: `Deactivate ${party.party_code}?`,
      message: 'The party stays in all history, but new sales can’t be recorded against it until you activate it again.',
      confirmLabel: 'Deactivate',
      tone: 'danger',
    });
    if (!ok) return;
  }
  try {
    await api.post(`/api/parties/${party.id}/status`, { status });
    toast(`${party.party_code} is now ${status.toLowerCase()}`);
    notifyChanged('party');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function remove(party) {
  const ok = await confirmDialog({
    title: `Delete ${party.party_code}?`,
    message: 'This party has no sales, so it can be deleted permanently.',
    confirmLabel: 'Delete',
    tone: 'danger',
  });
  if (!ok) return;
  try {
    await api.del(`/api/parties/${party.id}`);
    toast(`${party.party_code} deleted`);
    notifyChanged('party');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

async function openPartyView(party) {
  const defs = await store.fields('party');
  const pairs = [
    ['Party Code', party.party_code], ['Party Name', party.party_name], ['Party Type', party.party_type],
    ['Contact Person', party.contact_person || '—'], ['Phone Number', party.phone || '—'], ['Email', party.email || '—'],
    ['Status', statusChip(party.status)],
    ...defs.filter((d) => party.extra?.[d.key] !== undefined).map((d) => [d.label, String(party.extra[d.key])]),
  ];
  const dlg = openDialog({
    title: `${party.party_code} · ${party.party_name}`,
    subtitle: 'Party details',
    body: h('dl', { class: 'dl' }, pairs.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', {}, v)])),
    actions: [
      button('Close', { onClick: () => dlg.close() }),
      button('Edit', { kind: 'primary', iconName: 'edit', onClick: () => { dlg.close(); openPartyForm(party); } }),
    ],
  });
}

export async function render(root) {
  let parties = [];
  let defs = [];
  let type = '';
  let status = 'Active';

  const frame = pageFrame(root, {
    crumbs: 'Module',
    title: 'Party Master',
    subtitle: 'Customers, suppliers and other business parties.',
    actions: [
      session.is('owner') ? button('Columns', { iconName: 'columns', onClick: () => openColumnsDialog('party', 'Party Master') }) : null,  // a setting: owner only
      button('Import', {
        iconName: 'upload',
        onClick: () =>
          openImportDialog({
            title: 'Import parties',
            endpoint: '/api/parties/import',
            help: 'Rows are matched on Party Code. Needed columns: Party Code, Party Name, Party Type (Contact Person, Phone Number, Email and Status optional).',
            summary: (r) => `${r.created} new, ${r.updated} updated, ${r.unchanged} unchanged`,
            onDone: () => notifyChanged('party'),
          }),
      }),
      button('Export', { iconName: 'download', onClick: () => api.download('/api/parties/export', 'party_master.xlsx') }),
      button('Create Party', { kind: 'primary', iconName: 'plus', onClick: () => openPartyForm() }),
    ],
  });

  const meta = await store.meta();
  const search = searchBox('Search code, name, contact, email…', (q) => table.setSearch(q));
  const typeSelect = selectBox([{ value: '', label: 'All party types' }, ...meta.party_types], {
    label: 'Party type', onChange: (v) => { type = v; applyFilter(); },
  });
  const statusSelect = selectBox(
    [{ value: 'Active', label: 'Active' }, { value: 'Inactive', label: 'Inactive' }, { value: '', label: 'All statuses' }],
    { label: 'Status', value: 'Active', onChange: (v) => { status = v; applyFilter(); } },
  );
  const count = h('span', { class: 'count-pill' });

  const table = dataTable({
    columns: [],
    rows: [],
    onRowClick: (r) => openPartyView(r),
    rowClass: (r) => (r.status === 'Active' ? '' : 'dim'),
    searchText: (r) => `${r.party_code} ${r.party_name} ${r.contact_person} ${r.phone} ${r.email} ${Object.values(r.extra || {}).join(' ')}`,
    sort: { key: 'party_code', dir: 1 },
    empty: (q, total) =>
      total
        ? emptyState('No parties match', 'Try a different search or filter.')
        : emptyState('No parties yet', 'Create a customer or supplier, or import a list from Excel.',
            button('Create Party', { kind: 'primary', iconName: 'plus', onClick: () => openPartyForm() })),
  });
  table.el.addEventListener('table:rendered', (e) => { count.textContent = `${e.detail.count} of ${parties.length} parties`; });

  const columns = () => [
    { key: 'party_code', label: 'Party Code', render: (r) => h('span', { class: 'cell-main nowrap', text: r.party_code }) },
    { key: 'party_name', label: 'Party Name' },
    { key: 'party_type', label: 'Party Type' },
    { key: 'contact_person', label: 'Contact Person' },
    { key: 'phone', label: 'Phone Number', render: (r) => h('span', { class: 'nowrap', text: r.phone }) },
    { key: 'email', label: 'Email' },
    ...defs.map((d) => ({ key: `x_${d.key}`, label: d.label, align: d.type === 'number' ? 'num' : '',
      sortValue: (r) => r.extra?.[d.key] ?? '', render: (r) => String(r.extra?.[d.key] ?? '') })),
    { key: 'status', label: 'Status', render: (r) => statusChip(r.status) },
    {
      key: 'actions',
      label: '',
      render: (r) =>
        h('div', {},
          iconButton('edit', 'Edit', () => openPartyForm(r)),
          iconButton('more', 'More actions', (e) =>
            openPopMenu(e.currentTarget, [
              r.status === 'Active'
                ? { label: 'Deactivate', icon: 'power', onClick: () => setStatus(r, 'Inactive') }
                : { label: 'Activate', icon: 'power', onClick: () => setStatus(r, 'Active') },
              'sep',
              { label: 'Delete', icon: 'trash', danger: true, disabled: r.in_use,
                title: r.in_use ? 'Parties with sales can’t be deleted. Deactivate instead.' : '', onClick: () => remove(r) },
            ]),
          ),
        ),
    },
  ];

  function applyFilter() {
    table.setFilter((r) => (!type || r.party_type === type) && (!status || r.status === status));
  }

  frame.body.append(card({
    flush: true,
    body: h('div', {}, h('div', { class: 'toolbar' }, search.el, typeSelect, statusSelect, h('div', { class: 'spacer' }), count), table.el),
  }));

  async function load() {
    [parties, defs] = await Promise.all([api.get('/api/parties'), store.fields('party')]);
    table.setColumns(columns());
    applyFilter();
    table.setRows(parties);
    frame.setSubtitle(`${num(parties.length, 0)} parties. Customers, suppliers and other business parties.`);
  }
  await load();
  return onDataChanged((entity) => { if (['party', 'sale'].includes(entity)) load(); });
}
