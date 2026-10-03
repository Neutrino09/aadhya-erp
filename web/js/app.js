// App shell: top menu (Home | New | Module | Sales) and hash router.
import { store } from './store.js';
import { h, icon, strip, button } from './ui/dom.js';
import { date } from './ui/format.js';
import { openPartForm } from './pages/parts.js';
import { openPartyForm } from './pages/parties.js';

const ROUTES = {
  home: { load: () => import('./pages/home.js'), menu: 'home', title: 'Home' },
  parts: { load: () => import('./pages/parts.js'), menu: 'module', title: 'Part Master' },
  parties: { load: () => import('./pages/parties.js'), menu: 'module', title: 'Party Master' },
  items: { load: () => import('./pages/items.js'), menu: 'module', title: 'Item Master Data' },
  inventory: { load: () => import('./pages/inventory.js'), menu: 'module', title: 'Inventory' },
  production: { load: () => import('./pages/production.js'), menu: 'module', title: 'Production Planning' },
  sales: { load: () => import('./pages/sales.js'), menu: 'sales', title: 'Sales' },
};

const MENU = [
  { key: 'home', label: 'Home', icon: 'home', href: '#/home' },
  {
    key: 'new',
    label: 'New',
    icon: 'plus',
    items: [
      { label: 'Part Create', text: 'Add a new part to Part Master', icon: 'part', action: () => openPartForm() },
      { label: 'Party Create', text: 'Add a customer, supplier or other party', icon: 'party', action: () => openPartyForm() },
    ],
  },
  {
    key: 'module',
    label: 'Module',
    icon: 'layers',
    items: [
      { label: 'Part Master', text: 'All parts: search, edit, import, export', icon: 'part', href: '#/parts' },
      { label: 'Party Master', text: 'Customers, suppliers and other parties', icon: 'party', href: '#/parties' },
      { label: 'Item Master Data', text: 'Component lists per item, with cost', icon: 'layers', href: '#/items' },
      { label: 'Inventory', text: 'Stock on hand, Stock In, adjustments', icon: 'stock', href: '#/inventory' },
      { label: 'Production Planning', text: 'Check components and post production', icon: 'factory', href: '#/production' },
    ],
  },
  { key: 'sales', label: 'Sales', icon: 'cart', href: '#/sales' },
];

const view = document.getElementById('view');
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

for (const entry of MENU) {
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
document.getElementById('today').textContent = date(new Date().toISOString().slice(0, 10));
store.meta().then((m) => {
  document.getElementById('company').textContent = m.company;
  document.getElementById('version').textContent = `v${m.version}`;
}).catch(() => {});

// ---------- router ----------
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  const parts = path.split('/').filter(Boolean);
  return { name: parts[0] || 'home', id: parts[1] || null, query: new URLSearchParams(qs || '') };
}

async function route() {
  const { name, id, query } = parseHash();
  if (name === 'new') {
    // deep links: #/new/part, #/new/party
    history.replaceState(null, '', id === 'party' ? '#/parties' : '#/parts');
    await route();
    if (id === 'party') openPartyForm(); else openPartForm();
    return;
  }
  const def = ROUTES[name];
  if (!def) {
    location.hash = '#/home';
    return;
  }
  closeMenus();
  setActive(def.menu);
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

window.addEventListener('hashchange', route);
if (!location.hash) history.replaceState(null, '', '#/home');
route();
