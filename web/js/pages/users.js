// Users (owner only): add people, change their role, switch logins off, reset passwords.
import { api, notifyChanged } from '../api.js';
import { session } from '../session.js';
import { confirmDialog, openDialog } from '../ui/dialog.js';
import { button, chip, emptyState, h, iconButton, strip } from '../ui/dom.js';
import { buildForm } from '../ui/form.js';
import { card, onDataChanged, pageFrame } from '../ui/page.js';
import { openPopMenu } from '../ui/popmenu.js';
import { dataTable } from '../ui/table.js';
import { toast } from '../ui/toast.js';

const ROLES = [
  { value: 'floor', label: 'Floor', text: 'Records production and stock. Never sees rates, costs, sales or customers.' },
  { value: 'accounts', label: 'Accounts', text: 'Sales, parties, rates and reports. Can’t change stock counts or settings.' },
  { value: 'viewer', label: 'Viewer', text: 'Can look at the dashboard and stock, nothing else.' },
  { value: 'owner', label: 'Owner', text: 'Everything, including users, settings, rates and reports.' },
];
const roleText = (role) => ROLES.find((r) => r.value === role)?.text || '';

// A temporary password that is easy to read out over the phone: three short words of letters and digits.
function suggestPassword() {
  const letters = 'abcdefghjkmnpqrstuvwxyz';
  const digits = '23456789';
  const pick = (set, n) => Array.from(crypto.getRandomValues(new Uint32Array(n)), (x) => set[x % set.length]).join('');
  return `${pick(letters, 4)}-${pick(digits, 4)}-${pick(letters, 4)}`;
}

function when(iso) {
  if (!iso) return 'Never';
  return new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function passwordField(form) {
  return button('Suggest one', { iconName: 'refresh', onClick: () => form.set('password', suggestPassword()) });
}

function openUserForm(user = null) {
  const fields = [
    user
      ? { key: 'username', label: 'User name', readonly: true }
      : { key: 'username', label: 'User name', required: true, maxlength: 40, placeholder: 'e.g. ravi', hint: 'What they type to log in. Letters and numbers, no spaces.' },
    { key: 'full_name', label: 'Full name', required: true, maxlength: 120, placeholder: 'e.g. Ravi Kumar' },
    {
      key: 'role', label: 'Role', type: 'select', required: true, placeholder: user ? undefined : 'Choose a role',
      options: ROLES.map((r) => ({ value: r.value, label: r.label })),
      onChange: (v) => { roleHint.textContent = roleText(v); },
    },
  ];
  if (!user) {
    fields.push({ key: 'password', label: 'Temporary password', required: true, maxlength: 128, value: suggestPassword(),
      hint: 'Give this to the person. They must choose their own password the first time they log in.' });
  } else {
    fields.push({ key: 'is_active', label: 'Login', type: 'select', options: [
      { value: 'true', label: 'On: can log in' }, { value: 'false', label: 'Off: can’t log in' }] });
  }
  const form = buildForm(fields, user ? { ...user, is_active: String(user.is_active) } : {});
  const roleHint = h('div', { class: 'field-hint', text: user ? roleText(user.role) : '' });
  const msg = h('div');
  const dlg = openDialog({
    title: user ? `Edit ${user.username}` : 'Add a user',
    subtitle: user ? user.full_name : 'Someone who will log in to Aadhya ERP',
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el, roleHint),
    left: user ? null : passwordField(form),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button(user ? 'Save' : 'Add user', { kind: 'primary', onClick: save })],
  });

  async function save() {
    msg.replaceChildren();
    if (!form.validate()) return;
    const v = form.values();
    dlg.setBusy(true);
    try {
      if (user) {
        await api.put(`/api/users/${user.id}`, { full_name: v.full_name, role: v.role, is_active: v.is_active === 'true' });
        toast(`${user.username} saved`);
      } else {
        const saved = await api.post('/api/users', { username: v.username, full_name: v.full_name, role: v.role, password: v.password });
        showPassword(saved, v.password, 'added');
      }
      dlg.close();
      notifyChanged('user');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
      if (err.status === 409 && !user) form.setError('username', err.message);
    }
  }
}

function showPassword(user, password, what) {
  const dlg = openDialog({
    title: `${user.full_name} ${what}`,
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
      h('p', { style: { margin: 0 } }, 'Tell them these details. They choose their own password when they first log in.'),
      h('dl', { class: 'dl' },
        h('dt', { text: 'User name' }), h('dd', { class: 'mono', text: user.username }),
        h('dt', { text: 'Temporary password' }), h('dd', { class: 'mono', text: password })),
      strip('info', 'This password is shown only now. If it gets lost, reset it again.')),
    actions: [button('Done', { kind: 'primary', onClick: () => dlg.close() })],
  });
}

function openResetDialog(user) {
  const form = buildForm([{ key: 'password', label: 'Temporary password', required: true, maxlength: 128, value: suggestPassword(),
    hint: `${user.full_name} is logged out everywhere and must choose a new password at the next login.` }]);
  const msg = h('div');
  const dlg = openDialog({
    title: `Reset password for ${user.username}`,
    subtitle: user.full_name,
    body: h('div', { style: { display: 'flex', flexDirection: 'column', gap: '12px' } }, msg, form.el),
    left: passwordField(form),
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Reset password', { kind: 'primary', onClick: save })],
  });

  async function save() {
    if (!form.validate()) return;
    const password = form.get('password');
    dlg.setBusy(true);
    try {
      await api.post(`/api/users/${user.id}/password`, { password });
      dlg.close();
      showPassword(user, password, 'has a new temporary password');
      notifyChanged('user');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}

async function setActive(user, isActive) {
  if (!isActive) {
    const ok = await confirmDialog({
      title: `Switch off ${user.username}?`,
      message: `${user.full_name} is logged out at once and can’t log in until you switch the login on again. Their past work stays in the records.`,
      confirmLabel: 'Switch off',
      tone: 'danger',
    });
    if (!ok) return;
  }
  try {
    await api.put(`/api/users/${user.id}`, { full_name: user.full_name, role: user.role, is_active: isActive });
    toast(`${user.username} ${isActive ? 'can log in again' : 'is switched off'}`);
    notifyChanged('user');
  } catch (err) {
    toast(err.message, { type: 'error' });
  }
}

export async function render(root) {
  let users = [];
  const frame = pageFrame(root, {
    crumbs: 'Owner',
    title: 'Users',
    subtitle: 'Who can log in, and what each person can do.',
    actions: [button('Add user', { kind: 'primary', iconName: 'plus', onClick: () => openUserForm() })],
  });
  const me = session.user();
  const table = dataTable({
    columns: [
      { key: 'username', label: 'User name', render: (r) => h('span', { class: 'cell-main nowrap', text: r.username }) },
      { key: 'full_name', label: 'Full name' },
      { key: 'role', label: 'Role', sortValue: (r) => r.role_label, render: (r) => h('span', { title: roleText(r.role), text: r.role_label }) },
      {
        key: 'is_active', label: 'Login', sortValue: (r) => (r.is_active ? 0 : 1),
        render: (r) => (r.is_active
          ? (r.must_change_password ? chip('Waiting for first login', 'low') : chip('On', 'ok'))
          : chip('Off')),
      },
      { key: 'last_login_at', label: 'Last login', sortValue: (r) => r.last_login_at || '', render: (r) => h('span', { class: 'nowrap', text: when(r.last_login_at) }) },
      {
        key: 'actions', label: '',
        render: (r) => h('div', {},
          iconButton('edit', 'Edit', () => openUserForm(r)),
          iconButton('more', 'More actions', (e) => openPopMenu(e.currentTarget, [
            { label: 'Reset password', icon: 'refresh', onClick: () => openResetDialog(r) },
            r.is_active
              ? { label: 'Switch off login', icon: 'power', danger: true, disabled: r.id === me?.id,
                  title: r.id === me?.id ? 'You can’t switch off your own login.' : '', onClick: () => setActive(r, false) }
              : { label: 'Switch login on', icon: 'power', onClick: () => setActive(r, true) },
          ]))),
      },
    ],
    rows: [],
    rowClass: (r) => (r.is_active ? '' : 'dim'),
    searchText: (r) => `${r.username} ${r.full_name} ${r.role_label}`,
    sort: { key: 'username', dir: 1 },
    empty: () => emptyState('No users yet'),
  });
  frame.body.append(
    card({ flush: true, body: table.el }),
    card({
      title: 'What each role can do',
      body: h('dl', { class: 'dl' }, ROLES.flatMap((r) => [h('dt', { text: r.label }), h('dd', { text: r.text })])),
    }),
  );

  async function load() {
    users = await api.get('/api/users');
    table.setRows(users);
    frame.setSubtitle(`${users.filter((u) => u.is_active).length} people can log in. Who can log in, and what each person can do.`);
  }
  await load();
  return onDataChanged((entity) => { if (entity === 'user') load(); });
}
