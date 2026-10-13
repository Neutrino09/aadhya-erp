// App shell: login, top menu (Home | New | Module | Production Planning | Sales), user menu and hash router.
import { api } from './api.js';
import { session } from './session.js';
import { store } from './store.js';
import { h, icon, strip, button } from './ui/dom.js';
import { date, todayIso } from './ui/format.js';
import { openPopMenu } from './ui/popmenu.js';
import { openPartForm } from './pages/parts.js';
import { openPartyForm } from './pages/parties.js';
import { openPasswordDialog, renderLogin, renderPasswordChoice } from './pages/login.js';

// Who sees which screen. The server checks every request anyway; this only keeps the menus
// to what each person can use (see app/permissions.py for the real rules).
const ALL = ['owner', 'accounts', 'floor', 'viewer'];
const MONEY = ['owner', 'accounts'];

const ROUTES = {
  home: { load: () => import('./pages/home.js'), menu: 'home', title: 'Home', roles: ALL },
  parts: { load: () => import('./pages/parts.js'), menu: 'module', section: 'purchase', title: 'Part Master', roles: ALL },
  parties: { load: () => import('./pages/parties.js'), menu: 'module', section: 'purchase', title: 'Party Master', roles: MONEY },
  items: { load: () => import('./pages/items.js'), menu: 'module', section: 'purchase', title: 'Bill of Material', roles: MONEY },
  inventory: { load: () => import('./pages/inventory.js'), menu: 'module', title: 'Inventory', roles: ALL },
  production: { load: () => import('./pages/production.js'), menu: 'production', title: 'Production Planning', roles: ['owner', 'accounts', 'floor'] },
  sales: { load: () => import('./pages/sales.js'), menu: 'sales', title: 'Sales', roles: MONEY },
  users: { load: () => import('./pages/users.js'), menu: '', title: 'Users', roles: ['owner'] },
  audit: { load: () => import('./pages/audit.js'), menu: '', title: 'Audit trail', roles: ['owner'] },
};

const MENU = [
  { key: 'home', label: 'Home', icon: 'home', href: '#/home' },
  {
    key: 'new',
    label: 'New',
    icon: 'plus',
    items: [
      { label: 'Part Create', text: 'Add a new part to Part Master', icon: 'part', action: () => openPartForm(), roles: MONEY },
      { label: 'Party Create', text: 'Add a customer, supplier or other party', icon: 'party', action: () => openPartyForm(), roles: MONEY },
    ],
  },
  {
    key: 'module',
    label: 'Module',
    icon: 'layers',
    items: [
      { label: 'Inventory', text: 'Stock on hand, Stock In, adjustments', icon: 'stock', href: '#/inventory', roles: ROUTES.inventory.roles },
      { label: 'Purchase', text: 'Part Master, Party Master and Bill of Material', icon: 'cart', href: '#/parts', roles: ROUTES.parts.roles },
    ],
  },
  { key: 'production', label: 'Production Planning', icon: 'factory', href: '#/production', roles: ROUTES.production.roles },
  { key: 'sales', label: 'Sales', icon: 'cart', href: '#/sales', roles: ROUTES.sales.roles },
];

const view = document.getElementById('view');
const sectionBar = document.getElementById('section-bar');
const menuEl = document.getElementById('menu');
const buttons = {};
let openKey = null;
let cleanup = null;
let renderSeq = 0;

// ---------- menu ----------
function closeMenus(focusButton = false) {
  if (!openKey) return;
  const btn = buttons[openKey];
  btn.setAttribute('aria-expanded', 'false');
  btn.parentElement.querySelector('.dropdown').hidden = true;
  if (focusButton) btn.focus();
  openKey = null;
}

function openMenu(key, focusFirst = false) {
  closeMenus();
  const btn = buttons[key];
  const dd = btn.parentElement.querySelector('.dropdown');
  dd.hidden = false;
  btn.setAttribute('aria-expanded', 'true');
  openKey = key;
  if (focusFirst) dd.querySelector('.dropdown-item')?.focus();
}

function visibleMenu(role) {
  const can = (x) => !x.roles || x.roles.includes(role);
  return MENU.filter(can)
    .map((entry) => (entry.items ? { ...entry, items: entry.items.filter(can) } : entry))
    .filter((entry) => !entry.items || entry.items.length);
}

function buildMenu(role) {
  for (const entry of visibleMenu(role)) {
    const li = h('li');
    if (!entry.items) {
      const a = h('a', { class: 'menu-btn', href: entry.href, style: { textDecoration: 'none' } }, icon(entry.icon), entry.label);
      buttons[entry.key] = a;
      li.append(a);
    } else {
      const btn = h(
        'button',
        { class: 'menu-btn', type: 'button', 'aria-haspopup': 'true', 'aria-expanded': 'false' },
        icon(entry.icon),
        entry.label,
        icon('chevron', 'chev'),
      );
      const dd = h(
        'div',
        { class: 'dropdown', role: 'menu', hidden: true },
        entry.items.map((item) =>
          h(
            'button',
            {
              class: 'dropdown-item',
              type: 'button',
              role: 'menuitem',
              onclick: () => {
                closeMenus();
                if (item.href) location.hash = item.href;
                else item.action();
              },
            },
            h('span', { class: 'di-icon' }, icon(item.icon)),
            h('span', {}, h('strong', { text: item.label }), h('small', { text: item.text })),
          ),
        ),
      );
      btn.addEventListener('click', () => (openKey === entry.key ? closeMenus() : openMenu(entry.key)));
      btn.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowDown') { e.preventDefault(); openMenu(entry.key, true); }
      });
      dd.addEventListener('keydown', (e) => {
        const items = [...dd.querySelectorAll('.dropdown-item')];
        const i = items.indexOf(document.activeElement);
        if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
        if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
        if (e.key === 'Escape') { e.preventDefault(); closeMenus(true); }
        if (e.key === 'Tab') closeMenus();
      });
      buttons[entry.key] = btn;
      li.append(btn, dd);
    }
    menuEl.append(li);
  }
}

document.addEventListener('pointerdown', (e) => {
  if (openKey && !e.target.closest('.menu')) closeMenus();
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && openKey) closeMenus(true);
});

function setActive(menuKey) {
  for (const [key, btn] of Object.entries(buttons)) btn.classList.toggle('active', key === menuKey);
}

// ---------- shell right side ----------
const live = document.getElementById('live');
document.addEventListener('aadhya:net', (e) => {
  live.classList.toggle('offline', !e.detail.online);
  live.querySelector('span:last-child').textContent = e.detail.online ? 'Live' : 'Offline';
});
const clock = document.getElementById('clock');
const tick = () => {
  document.getElementById('today').textContent = date(todayIso());  // the local date, so it rolls over at midnight
  clock.textContent = new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
};
tick();
setInterval(tick, 10000);

// Dark (default) or bright screen, per device (js/theme.js sets it before the page draws).
const isBright = () => document.documentElement.getAttribute('data-theme') === 'light';
function setBright(bright) {
  if (bright) document.documentElement.setAttribute('data-theme', 'light');
  else document.documentElement.removeAttribute('data-theme');
  try { localStorage.setItem('aadhya-theme', bright ? 'light' : 'dark'); } catch { /* storage blocked: this visit only */ }
}

const ROLE_LABELS = { owner: 'Owner', floor: 'Floor', accounts: 'Accounts', viewer: 'Viewer' };

function userMenu(user) {
  const btn = h('button', { class: 'user-btn', type: 'button', title: `${user.full_name} (${ROLE_LABELS[user.role]})`, 'aria-haspopup': 'true' },
    h('span', { class: 'user-mark', 'aria-hidden': 'true', text: user.full_name.trim().charAt(0).toUpperCase() }),
    h('span', { class: 'user-name', text: user.full_name }));
  btn.addEventListener('click', () => openPopMenu(btn, [
    { label: `${user.username} · ${ROLE_LABELS[user.role]}`, icon: 'party', disabled: true },
    'sep',
    user.role === 'owner' ? { label: 'Users', icon: 'party', onClick: () => { location.hash = '#/users'; } } : null,
    user.role === 'owner' ? { label: 'Audit trail', icon: 'history', onClick: () => { location.hash = '#/audit'; } } : null,
    { label: 'Change password', icon: 'edit', onClick: () => openPasswordDialog() },
    isBright()
      ? { label: 'Dark screen', icon: 'moon', onClick: () => setBright(false) }
      : { label: 'Bright screen (for daylight)', icon: 'sun', onClick: () => setBright(true) },
    { label: 'Log out', icon: 'power', onClick: logOut },
  ].filter(Boolean)));
  return btn;
}

async function logOut() {
  try { await api.post('/api/auth/logout'); } catch { /* logged out anyway */ }
  location.replace(location.pathname);  // back to the login screen, nothing of this session left in memory
}

// ---------- Purchase section: Part Master, Party Master and Bill of Material share one tab bar above the page ----------
const PURCHASE_TABS = ['parts', 'parties', 'items'];
function purchaseTabs(current) {
  const role = session.user()?.role;
  const tabs = PURCHASE_TABS.filter((r) => ROUTES[r].roles.includes(role));
  if (tabs.length < 2) return null;  // Floor and Viewer have Part Master only: nothing to switch between
  return h('nav', { class: 'section-tabs', 'aria-label': 'Purchase' },
    h('span', { class: 'section-name', text: 'Purchase' }),
    ...tabs.map((r) => h('a', { class: 'section-tab', href: `#/${r}`, 'aria-current': r === current ? 'page' : 'false', text: ROUTES[r].title })));
}

// ---------- router ----------
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  const parts = path.split('/').filter(Boolean);
  return { name: parts[0] || 'home', id: parts[1] || null, query: new URLSearchParams(qs || '') };
}

async function route() {
  const { name, id, query } = parseHash();
  if (name === 'new' && session.is(...MONEY)) {
    // deep links: #/new/part, #/new/party
    history.replaceState(null, '', id === 'party' ? '#/parties' : '#/parts');
    await route();
    if (id === 'party') openPartyForm(); else openPartForm();
    return;
  }
  const def = ROUTES[name];
  if (!def || !def.roles.includes(session.user()?.role)) {
    location.hash = '#/home';
    return;
  }
  closeMenus();
  setActive(def.menu);
  const tabs = def.section === 'purchase' ? purchaseTabs(name) : null;  // set before the page loads: no flicker between tabs
  sectionBar.replaceChildren(...(tabs ? [tabs] : []));
  document.title = `${def.title} · Aadhya ERP`;
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const seq = ++renderSeq;
  view.classList.add('loading');
  try {
    const mod = await def.load();
    if (seq !== renderSeq) return;
    const result = await mod.render(view, { id }, query);
    if (seq !== renderSeq) { if (typeof result === 'function') result(); return; }
    cleanup = typeof result === 'function' ? result : null;

  } catch (err) {
    if (seq !== renderSeq) return;
    console.error(err);
    view.replaceChildren(
      h('div', { class: 'page-body' },
        strip('error', `This screen couldn’t load: ${err.message}`),
        h('div', {}, button('Try again', { kind: 'primary', iconName: 'refresh', onClick: route }))),
    );
  } finally {
    if (seq === renderSeq) view.classList.remove('loading');
  }
}

// ---------- start: log in first ----------
let started = false;

const LOGGED_OUT_NOTE = 'aadhya-logged-out';

function showLogin() {
  let notice;
  try {
    notice = sessionStorage.getItem(LOGGED_OUT_NOTE) ? 'You were logged out. Log in again to carry on.' : undefined;
    sessionStorage.removeItem(LOGGED_OUT_NOTE);
  } catch { /* storage blocked: no notice */ }
  // A fresh page after logging in: no data from the previous person stays in memory.
  renderLogin(view, { notice, onDone: () => location.reload() });
}

function startApp(user) {
  session.set(user);
  buildMenu(user.role);
  document.body.classList.remove('signed-out');
  document.getElementById('user-slot').replaceChildren(userMenu(user));
  store.meta().then((m) => {
    document.getElementById('company').textContent = m.company;
    document.getElementById('version').textContent = `v${m.version}`;
  }).catch(() => {});
  started = true;
  window.addEventListener('hashchange', route);
  if (!location.hash) history.replaceState(null, '', '#/home');
  route();
}

document.addEventListener('aadhya:login-required', () => {
  if (!started) { showLogin(); return; }
  // Logged out while using the app (expired, switched off, password reset elsewhere): reload, so no screen,
  // dialog or menu with the previous person's data stays open above the login.
  started = false;
  try { sessionStorage.setItem(LOGGED_OUT_NOTE, '1'); } catch { /* storage blocked: no notice */ }
  location.reload();
});
document.addEventListener('aadhya:password-required', () => location.reload());

async function boot() {
  let me;
  try {
    me = await api.get('/api/auth/me');
  } catch (err) {
    if (err.status === 401) return;  // the login screen is already showing (aadhya:login-required)
    view.replaceChildren(h('div', { class: 'page-body' },
      strip('error', `Aadhya ERP couldn’t start: ${err.message}`),
      h('div', {}, button('Try again', { kind: 'primary', iconName: 'refresh', onClick: () => location.reload() }))));
    return;
  }
  if (me.must_change_password) {
    renderPasswordChoice(view, me, { onDone: () => location.reload() });
    return;
  }
  startApp(me);
}

boot();
