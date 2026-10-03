// Home: live dashboard. Every number comes from /api/dashboard and refreshes on its own.
import { api } from '../api.js';
import { session } from '../session.js';
import { barChart, meter, stockHealth } from '../ui/charts.js';
import { button, emptyState, h, icon, stockChip } from '../ui/dom.js';
import { date, dateTime, money, money0, moneyShort, num, plural, signed, time } from '../ui/format.js';
import { card, onDataChanged, pageFrame } from '../ui/page.js';

const REFRESH_MS = 15000;

function kpi({ label, iconName, value, foot, href, tone = '' }) {
  const el = h(
    href ? 'a' : 'div',
    { class: `card kpi ${href ? 'clickable' : ''} ${tone}`.trim(), href, style: { textDecoration: 'none', color: 'inherit' } },
    h('div', { class: 'kpi-label' }, icon(iconName), label),
    h('div', { class: 'kpi-value', text: value }),
    h('div', { class: 'kpi-foot' }, foot),
  );
  return el;
}

function miniTable(headers, rows) {
  return h(
    'div',
    { class: 'table-wrap' },
    h(
      'table',
      { class: 'data' },
      h('thead', {}, h('tr', {}, headers.map(([label, align]) => h('th', { class: align || '', text: label })))),
      h('tbody', {}, rows),
    ),
  );
}

export async function render(root) {
  // Floor and Viewer get quantities only: the server sends them no money or sales at all.
  const seesMoney = session.is('owner', 'accounts');
  const overview = seesMoney ? 'Live overview of stock and sales' : 'Live overview of stock';
  const frame = pageFrame(root, {
    title: 'Home',
    subtitle: overview,
    actions: [button('Refresh', { iconName: 'refresh', onClick: () => load() })],
  });
  const body = frame.body;
  let showCategoryTable = false;
  let last = null;

  function renderAll(d) {
    const k = d.kpis;
    const tiles = !seesMoney ? h(
      'div',
      { class: 'grid grid-4' },
      kpi({
        label: 'Total items', iconName: 'part', value: num(k.total_items, 0),
        foot: [`Active parts · ${plural(k.item_count, 'producible item')}`], href: '#/parts',
      }),
      kpi({
        label: 'Critical stock', iconName: 'alert', value: num(k.critical_count, 0), tone: 'kpi-crit',
        foot: ['Parts at or below critical level'], href: '#/inventory?status=critical',
      }),
      kpi({
        label: 'Low stock', iconName: 'stock', value: num(k.low_count, 0),
        foot: ['Parts at or below the low level'], href: '#/inventory?status=attention',
      }),
      kpi({
        label: 'Out of stock', iconName: 'stock', value: num(k.out_count, 0),
        foot: ['Active parts with nothing on hand'], href: '#/inventory?status=out',
      }),
    ) : h(
      'div',
      { class: 'grid grid-4' },
      kpi({
        label: 'Inventory stock value', iconName: 'stock', value: money0(k.inventory_value), tone: 'kpi-accent',
        foot: [`${plural(k.total_items, 'active part')} valued at their rate`], href: '#/inventory',
      }),
      kpi({
        label: 'Critical stock value', iconName: 'alert', value: money0(k.critical_value), tone: 'kpi-crit',
        foot: [`${plural(k.critical_count, 'part')} at or below critical level`], href: '#/inventory?status=critical',
      }),
      kpi({
        label: 'Total sales', iconName: 'cart', value: money0(k.total_sales),
        foot: [`${plural(k.sales_count, 'sale')} · this month ${moneyShort(k.month_sales)}`], href: '#/sales',
      }),
      kpi({
        label: 'Total items', iconName: 'part', value: num(k.total_items, 0),
        foot: [`Active parts · ${plural(k.item_count, 'producible item')}`], href: '#/parts',
      }),
    );

    // Stock health (part-to-whole by status)
    const health = card({
      title: 'Stock health',
      subtitle: `${plural(k.total_items, 'active part')} by stock status. Click a status to see the parts.`,
      body: stockHealth(d.status_counts, (key) => { location.hash = `#/inventory?status=${key}`; }),
    });

    // Stock value by category (one measure across categories -> bars, sorted)
    const cats = (d.value_by_category || []).filter((c) => c.value > 0).slice(0, 10);
    const toggle = button(showCategoryTable ? 'Chart' : 'Table', {
      kind: 'ghost small',
      onClick: () => { showCategoryTable = !showCategoryTable; renderAll(last); },
    });
    const valueBody = !cats.length
      ? emptyState('No stock value yet', 'Receive stock with a rate (Inventory → Stock In) to see value by category.')
      : showCategoryTable
        ? miniTable([['Category'], ['Value', 'num'], ['Share', 'num']],
            cats.map((c) => h('tr', {}, h('td', { text: c.category }), h('td', { class: 'num', text: money(c.value) }),
              h('td', { class: 'num', text: `${Math.round((c.value / (k.inventory_value || 1)) * 100)}%` }))))
        : barChart(cats.map((c) => ({ label: c.category, value: c.value })), { format: moneyShort, width: 520, labelWidth: 120 });
    const valueCard = card({ title: 'Stock value by category', subtitle: 'Quantity on hand × rate', actions: cats.length ? [toggle] : [], body: valueBody });

    // Low stock
    // The meter shows stock against the low level (or the critical level when only that is set).
    const levelText = (p) => [p.min_level ? `low ${num(p.min_level)}` : '', p.critical_level ? `critical ${num(p.critical_level)}` : '']
      .filter(Boolean).join(' · ');
    const lowRows = d.low_stock.slice(0, 8).map((p) =>
      h('tr', {},
        h('td', {}, h('div', { class: 'cell-main nowrap', text: p.part_no }), h('div', { class: 'cell-sub', text: p.part_name })),
        h('td', { class: 'num', text: `${num(p.qty)} ${p.unit}` }),
        h('td', { style: { width: '34%' } },
          meter(p.qty, p.min_level || p.critical_level, p.status),
          h('div', { class: 'cell-sub', text: `Levels: ${levelText(p)}` })),
        h('td', {}, stockChip(p.status, p.status_label))));
    const lowCard = card({
      title: 'Low stock items',
      subtitle: `${plural(d.low_stock.length, 'part')} at or below the low or critical level`,
      actions: d.low_stock.length ? [h('a', { class: 'btn ghost small', href: '#/inventory?status=attention', text: 'View in Inventory' })] : [],
      flush: true,
      body: d.low_stock.length
        ? miniTable([['Part'], ['On hand', 'num'], ['Level'], ['Status']], lowRows)
        : h('div', {}, emptyState('Nothing is running low', 'Set low and critical levels in Inventory → Levels & rate to get warnings here.')),
    });

    // Out of stock
    const outRows = d.out_of_stock.slice(0, 8).map((p) =>
      h('tr', {}, h('td', { class: 'cell-main nowrap', text: p.part_no }), h('td', { text: p.part_name }), h('td', { class: 'muted', text: p.category })));
    const more = d.out_of_stock.length - outRows.length;
    const outCard = card({
      title: 'Out-of-stock items',
      subtitle: `${plural(d.out_of_stock.length, 'active part')} with nothing on hand`,
      actions: d.out_of_stock.length ? [h('a', { class: 'btn ghost small', href: '#/inventory?status=out', text: more > 0 ? `View all ${d.out_of_stock.length}` : 'View in Inventory' })] : [],
      flush: true,
      body: d.out_of_stock.length
        ? miniTable([['Part No.'], ['Part Name'], ['Category']], outRows)
        : h('div', {}, emptyState('Every active part has stock', '')),
    });

    // Recent transactions
    const txRows = d.recent_transactions.map((t) =>
      h('tr', {},
        h('td', { class: 'nowrap muted', text: dateTime(t.posted_at) }),
        h('td', {}, h('div', { class: 'cell-main nowrap', text: t.part_no }), h('div', { class: 'cell-sub', text: t.part_name })),
        h('td', { text: t.type_label }),
        h('td', { text: t.reference || '—' }),
        h('td', { class: `num ${t.qty < 0 ? 'qty-out' : 'qty-in'}`, text: `${signed(t.qty)} ${t.unit}` }),
        h('td', { class: 'num', text: num(t.balance_after) })));
    const txCard = card({
      title: 'Recent inventory transactions',
      actions: [h('a', { class: 'btn ghost small', href: '#/inventory?tab=moves', text: 'All movements' })],
      flush: true,
      body: txRows.length
        ? miniTable([['When'], ['Part'], ['Type'], ['Reference'], ['Qty', 'num'], ['Balance', 'num']], txRows)
        : h('div', {}, emptyState('No stock movements yet', 'Stock In, production, sales and adjustments show up here.')),
    });

    // Recent sales
    const saleRows = (d.recent_sales || []).map((s) =>
      h('tr', {},
        h('td', {}, h('div', { class: 'cell-main nowrap', text: s.number }), h('div', { class: 'cell-sub', text: date(s.doc_date) })),
        h('td', { text: s.party_name }),
        h('td', { text: `${num(s.qty)} × ${s.part_no}` }),
        h('td', { class: 'num', text: money(s.amount) })));
    const salesCard = card({
      title: 'Recent sales',
      actions: [h('a', { class: 'btn ghost small', href: '#/sales', text: 'All sales' })],
      flush: true,
      body: saleRows.length
        ? miniTable([['Sale'], ['Party'], ['Item'], ['Amount', 'num']], saleRows)
        : h('div', {}, emptyState('No sales yet', 'Record one under Sales.')),
    });

    body.replaceChildren(
      tiles,
      h('div', { class: 'grid grid-7-5 align-start' },
        h('div', { class: 'stack' }, health, lowCard),
        h('div', { class: 'stack' }, seesMoney ? valueCard : null, outCard)),
      seesMoney ? h('div', { class: 'grid grid-7-5 align-start' }, txCard, salesCard) : txCard,
    );
  }

  async function load() {
    body.classList.add('loading');
    try {
      last = await api.get('/api/dashboard');
      renderAll(last);
      frame.setSubtitle(`${overview} · updated ${time()}`);
    } catch (err) {
      frame.setSubtitle(`Couldn’t refresh: ${err.message}`);
    } finally {
      body.classList.remove('loading');
    }
  }

  await load();
  const timer = setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
  const onFocus = () => load();
  window.addEventListener('focus', onFocus);
  const off = onDataChanged(() => load());
  return () => {
    clearInterval(timer);
    window.removeEventListener('focus', onFocus);
    off();
  };
}
