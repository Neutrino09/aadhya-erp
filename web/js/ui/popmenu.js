// Small action menu anchored to a button (row "more" menus).
import { h, icon } from './dom.js';

let open;

function closeOpen() {
  if (open) {
    open.remove();
    open = null;
    document.removeEventListener('pointerdown', onOutside, true);
    document.removeEventListener('keydown', onKey, true);
    window.removeEventListener('scroll', closeOpen, true);
  }
}
function onOutside(e) {
  if (open && !open.contains(e.target)) closeOpen();
}
function onKey(e) {
  if (e.key === 'Escape') closeOpen();
  if (!open) return;
  const items = [...open.querySelectorAll('button:not([disabled])')];
  const i = items.indexOf(document.activeElement);
  if (e.key === 'ArrowDown') { items[(i + 1) % items.length]?.focus(); e.preventDefault(); }
  if (e.key === 'ArrowUp') { items[(i - 1 + items.length) % items.length]?.focus(); e.preventDefault(); }
}

/** items: [{ label, icon, onClick, danger, disabled }] or 'sep' */
export function openPopMenu(anchor, items) {
  closeOpen();
  const menu = h(
    'div',
    { class: 'popmenu', role: 'menu' },
    items.map((item) =>
      item === 'sep'
        ? h('hr')
        : h(
            'button',
            {
              type: 'button',
              role: 'menuitem',
              class: item.danger ? 'danger' : '',
              disabled: item.disabled,
              title: item.title,
              onclick: () => { closeOpen(); item.onClick(); },
            },
            item.icon ? icon(item.icon) : null,
            item.label,
          ),
    ),
  );
  document.body.append(menu);
  const r = anchor.getBoundingClientRect();
  const w = menu.offsetWidth;
  const hgt = menu.offsetHeight;
  let left = Math.min(r.right - w, window.innerWidth - w - 8);
  left = Math.max(8, left);
  let top = r.bottom + 4;
  if (top + hgt > window.innerHeight - 8) top = r.top - hgt - 4;
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  open = menu;
  setTimeout(() => {
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('scroll', closeOpen, true);
  });
  menu.querySelector('button:not([disabled])')?.focus();
}
