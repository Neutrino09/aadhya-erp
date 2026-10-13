// Module → Purchase → Party Master and New → Party Create.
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

// Bank details can be changed by the owner only (the server checks it again); Accounts see them but can't edit.
const canEditBank = () => session.is('owner');
const BANK_KEYS = ['bank_account_name', 'bank_name', 'bank_account_no', 'bank_ifsc', 'bank_branch'];
const DETAIL_KEYS = ['gstin', 'pan', 'state_code', 'msme_category', 'udyam_no', 'address', 'city', 'pincode', 'payment_days', 'payment_terms'];

export async function openPartyForm(party = null) {
  const [meta, defs] = await Promise.all([store.meta(), store.fields('party')]);
  const bankReadonly = !canEditBank();
  const form = buildForm(
    [
      { section: 'Business' },
      { key: 'party_code', label: 'Party Code', required: true, maxlength: 40, placeholder: 'e.g. FML', hint: 'Must be unique.' },
      { key: 'party_name', label: 'Party Name', required: true, maxlength: 200, placeholder: 'e.g. Force Motors Ltd' },
      { key: 'party_type', label: 'Party Type', type: 'select', required: true, options: meta.party_types, placeholder: 'Choose type' },
      { key: 'contact_person', label: 'Contact Person', maxlength: 120 },
      { key: 'phone', label: 'Phone Number', maxlength: 40, placeholder: 'e.g. +91 98765 43210' },
      {
        key: 'email', label: 'Email', maxlength: 160, placeholder: 'name@company.com',
        validate: (v) => (v && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v) ? 'Email doesn’t look right' : ''),
      },
      { section: 'Tax and registration' },
      { key: 'gstin', label: 'GSTIN', maxlength: 15, placeholder: '15 characters', hint: 'The state and PAN fill in from it. Leave empty for an unregistered party.',
        validate: (v) => (v && !/^[0-9]{2}[A-Za-z]{5}[0-9]{4}[A-Za-z][1-9A-Za-z]Z[0-9A-Za-z]$/.test(v.trim()) ? 'GSTIN must be 15 characters, like 23ABCDE1234F1Z5' : '') },
      { key: 'state_code', label: 'State', type: 'select', placeholder: 'Not set', options: (meta.states || []).map((x) => ({ value: x.code, label: `${x.code} · ${x.name}` })) },
      { key: 'pan', label: 'PAN', maxlength: 10, placeholder: '10 characters' },
      { key: 'msme_category', label: 'MSME category', type: 'select', placeholder: 'Not an MSME / not known', options: meta.msme_categories || [] },
      { key: 'udyam_no', label: 'Udyam number', maxlength: 25, placeholder: 'UDYAM-MP-00-0000000' },
      { section: 'Address' },
      { key: 'address', label: 'Address', type: 'textarea', span: 2, maxlength: 500 },
      { key: 'city', label: 'City', maxlength: 80 },
      { key: 'pincode', label: 'Pincode', maxlength: 6, placeholder: '6 digits' },
      { section: 'Payment terms' },
      { key: 'payment_days', label: 'Payment days', type: 'number', min: 0, step: 1, placeholder: 'e.g. 30', hint: 'Days allowed to pay after the invoice.' },
      { key: 'payment_terms', label: 'Payment terms (note)', maxlength: 200, placeholder: 'e.g. 30 days from invoice, by bank transfer' },
      { section: bankReadonly ? 'Bank details (only the owner can change these)' : 'Bank details' },
      { key: 'bank_account_name', label: 'Account holder', maxlength: 120, readonly: bankReadonly },
      { key: 'bank_name', label: 'Bank name', maxlength: 120, readonly: bankReadonly },
      { key: 'bank_account_no', label: 'Account number', maxlength: 18, readonly: bankReadonly, placeholder: '9 to 18 digits' },
      { key: 'bank_ifsc', label: 'IFSC', maxlength: 11, readonly: bankReadonly, placeholder: 'e.g. HDFC0001234' },
      { key: 'bank_branch', label: 'Branch', maxlength: 120, readonly: bankReadonly },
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
  // A full GSTIN fills in the state and the PAN when they are empty (the server checks them again).
  // Correcting a GSTIN replaces the state and PAN that the old one gave; ones typed by hand are left alone.
  let previous = String(party?.gstin || '').toUpperCase();
  form.controls.gstin.input.addEventListener('change', () => {
    const g = String(form.get('gstin') || '').trim().toUpperCase();
    form.set('gstin', g);
    if (g.length === 15) {
      const state = form.get('state_code');
      const pan = form.get('pan');
      if ((!state || (previous.length === 15 && state === previous.slice(0, 2))) && (meta.states || []).some((x) => x.code === g.slice(0, 2))) {
        form.set('state_code', g.slice(0, 2));
      }
      if (!pan || (previous.length === 15 && pan === previous.slice(2, 12))) form.set('pan', g.slice(2, 12));
    }
    previous = g;
  });

  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    const body = {
      party_code: v.party_code, party_name: v.party_name, party_type: v.party_type, contact_person: v.contact_person,
      phone: v.phone, email: v.email, status: party ? party.status : 'Active', extra: v.extra,
    };
    for (const k of DETAIL_KEYS) body[k] = v[k];
    if (canEditBank()) for (const k of BANK_KEYS) body[k] = v[k];  // Accounts don't send them: left as they are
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
  const dash = (x) => (x === null || x === undefined || x === '' ? '—' : String(x));
  const address = [party.address, [party.city, party.pincode].filter(Boolean).join(' ')].filter(Boolean).join(', ');
  const terms = [party.payment_days === null ? '' : `${party.payment_days} days`, party.payment_terms].filter(Boolean).join(' · ');
  const pairs = [
    ['Party Code', party.party_code], ['Party Name', party.party_name], ['Party Type', party.party_type],
    ['Contact Person', party.contact_person || '—'], ['Phone Number', party.phone || '—'], ['Email', party.email || '—'],
    ['GSTIN', dash(party.gstin)], ['PAN', dash(party.pan)], ['State', party.state ? `${party.state_code} · ${party.state}` : '—'],
    ['MSME', [party.msme_category, party.udyam_no].filter(Boolean).join(' · ') || '—'],
    ['Address', dash(address)], ['Payment terms', dash(terms)],
    ['Bank', party.bank_account_no ? `${dash(party.bank_account_name)} · ${dash(party.bank_name)} · ${party.bank_account_no} · ${dash(party.bank_ifsc)}${party.bank_branch ? ` · ${party.bank_branch}` : ''}` : '—'],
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
    crumbs: 'Purchase',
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
            help: 'Rows are matched on Party Code. Needed columns: Party Code, Party Name, Party Type. Optional: Contact Person, Phone Number, Email, Status, GSTIN, PAN, State, MSME Category, Udyam Number, Address, City, Pincode, Payment Days, Payment Terms. Bank columns (Account Holder, Bank Name, Account Number, IFSC, Branch) are read only when the owner imports; format the Account Number column as Text in Excel. Tip: Export gives you a file in the right format.',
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
    searchText: (r) => `${r.party_code} ${r.party_name} ${r.contact_person} ${r.phone} ${r.email} ${r.gstin} ${r.city} ${Object.values(r.extra || {}).join(' ')}`,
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
    { key: 'gstin', label: 'GSTIN', render: (r) => h('span', { class: 'nowrap', text: r.gstin || '' }) },
    { key: 'state', label: 'State', render: (r) => r.state || '' },
    { key: 'payment_days', label: 'Payment days', align: 'num', sortValue: (r) => r.payment_days ?? -1, render: (r) => (r.payment_days === null ? '' : String(r.payment_days)) },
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
