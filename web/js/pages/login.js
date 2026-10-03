// Login screen, the "choose your own password" screen and the Change password dialog.
import { api } from '../api.js';
import { openDialog } from '../ui/dialog.js';
import { button, h, strip } from '../ui/dom.js';
import { toast } from '../ui/toast.js';

const PASSWORD_MIN = 10;

function field(label, attrs) {
  const input = h('input', { class: 'input', ...attrs });
  const id = attrs.id;
  return { input, el: h('div', { class: 'field' }, h('label', { class: 'field-label', for: id, text: label }), input) };
}

function passwordFields({ withCurrent }) {
  const current = withCurrent
    ? field('Current password', { id: 'pw-current', type: 'password', autocomplete: 'current-password', required: true })
    : null;
  const next = field('New password', { id: 'pw-new', type: 'password', autocomplete: 'new-password', required: true, minlength: PASSWORD_MIN });
  const again = field('Type the new password again', { id: 'pw-again', type: 'password', autocomplete: 'new-password', required: true });
  const hint = h('div', { class: 'field-hint', text: `At least ${PASSWORD_MIN} characters. A short sentence you can remember works well.` });
  return {
    els: [current?.el, next.el, hint, again.el],
    check() {
      if (withCurrent && !current.input.value) return 'Type your current password.';
      if (next.input.value.length < PASSWORD_MIN) return `The new password must be at least ${PASSWORD_MIN} characters long.`;
      if (next.input.value !== again.input.value) return 'The two new passwords are different.';
      return '';
    },
    body: () => ({ current_password: current ? current.input.value : '', new_password: next.input.value }),
    focus: () => (current || next).input.focus(),
  };
}

function screen(root, ...children) {
  document.body.classList.add('signed-out');
  root.replaceChildren(h('div', { class: 'login-wrap' }, h('div', { class: 'login-card' }, ...children)));
}

/** The login screen. Calls onDone(user) after a good login. */
export function renderLogin(root, { onDone, notice } = {}) {
  document.title = 'Log in · Aadhya ERP';
  const msg = h('div', {}, notice ? strip('info', notice) : null);
  const user = field('User name', { id: 'login-user', autocomplete: 'username', autocapitalize: 'none', spellcheck: 'false', required: true });
  const pass = field('Password', { id: 'login-pass', type: 'password', autocomplete: 'current-password', required: true });
  const submit = button('Log in', { kind: 'primary', type: 'submit' });
  const form = h('form', { class: 'login-form', novalidate: true }, msg, user.el, pass.el, submit);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!user.input.value.trim() || !pass.input.value) {
      msg.replaceChildren(strip('error', 'Type your user name and password.'));
      return;
    }
    submit.disabled = true;
    try {
      const me = await api.post('/api/auth/login', { username: user.input.value.trim(), password: pass.input.value });
      onDone(me);
    } catch (err) {
      submit.disabled = false;
      pass.input.value = '';
      msg.replaceChildren(strip('error', err.message));
      pass.input.focus();
    }
  });
  screen(
    root,
    h('div', { class: 'login-brand' }, h('span', { class: 'brand-mark', 'aria-hidden': 'true', text: 'A' }), h('h1', { text: 'Aadhya ERP' })),
    h('p', { class: 'login-sub', text: 'Log in with the user name and password the owner gave you.' }),
    form,
    h('p', { class: 'login-foot', text: 'Forgot your password? Ask the owner to reset it.' }),
  );
  user.input.focus();
}

/** After logging in with a temporary password: choose your own before anything else. */
export function renderPasswordChoice(root, me, { onDone }) {
  document.title = 'Choose your password · Aadhya ERP';
  const msg = h('div');
  const fields = passwordFields({ withCurrent: true });
  const submit = button('Save my password', { kind: 'primary', type: 'submit' });
  const form = h('form', { class: 'login-form', novalidate: true }, msg, ...fields.els, submit);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const problem = fields.check();
    if (problem) {
      msg.replaceChildren(strip('error', problem));
      return;
    }
    submit.disabled = true;
    try {
      await api.post('/api/auth/password', fields.body());
      onDone();
    } catch (err) {
      submit.disabled = false;
      msg.replaceChildren(strip('error', err.message));
    }
  });
  screen(
    root,
    h('h1', { class: 'login-title', text: `Welcome, ${me.full_name}` }),
    h('p', { class: 'login-sub', text: 'You logged in with a temporary password. Choose your own password now. Nobody else, not even the owner, will know it.' }),
    h('p', { class: 'login-sub' }, 'For "Current password", type the temporary password.'),
    form,
  );
  fields.focus();
}

/** Change password, from the user menu. */
export function openPasswordDialog() {
  const msg = h('div');
  const fields = passwordFields({ withCurrent: true });
  const form = h('form', { class: 'login-form', novalidate: true }, msg, ...fields.els);
  const dlg = openDialog({
    title: 'Change password',
    subtitle: 'You stay logged in here. Other phones and computers where you are logged in are logged out.',
    body: form,
    actions: [button('Cancel', { onClick: () => dlg.close() }), button('Change password', { kind: 'primary', onClick: save })],
  });
  form.addEventListener('submit', (e) => { e.preventDefault(); save(); });

  async function save() {
    const problem = fields.check();
    if (problem) {
      msg.replaceChildren(strip('error', problem));
      return;
    }
    dlg.setBusy(true);
    try {
      await api.post('/api/auth/password', fields.body());
      dlg.close();
      toast('Password changed');
    } catch (err) {
      dlg.setBusy(false);
      msg.replaceChildren(strip('error', err.message));
    }
  }
}
