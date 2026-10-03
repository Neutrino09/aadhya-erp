// Data table: client-side search, filter and sort; sticky header; row actions.
import { emptyState, h } from './dom.js';

/**
 * dataTable({ columns, rows, rowKey, onRowClick, rowClass, empty, searchText, sort, footer, maxHeight, dense })
 * column: { key, label, align: 'num', sortable, sortValue(row), render(row), className, title }
 */
export function dataTable({
  columns,
  rows = [],
  rowKey = (r) => r.id,
  onRowClick,
  rowClass,
  empty = () => emptyState('Nothing here yet'),
  searchText = (r) => Object.values(r).join(' '),
  sort = null,
  footer,
  maxHeight,
  dense = false,
}) {
  let data = rows;
  let query = '';
  let filter = () => true;
  let sortState = sort; // { key, dir: 1 | -1 }
  let visible = [];

  const table = h('table', { class: dense ? 'data dense' : 'data' });
  const wrap = h('div', { class: 'table-wrap', style: maxHeight ? { maxHeight } : null }, table);

  function sortValue(col, row) {
    if (col.sortValue) return col.sortValue(row);
    const v = row[col.key];
    return v === null || v === undefined ? '' : v;
  }

  function compare(a, b) {
    if (typeof a === 'number' && typeof b === 'number') return a - b;
    return String(a).localeCompare(String(b), 'en', { numeric: true, sensitivity: 'base' });
  }

  function renderHead() {
    const tr = h('tr');
    for (const col of columns) {
      const sortable = col.sortable !== false && col.key !== 'actions';
      const active = sortState && sortState.key === col.key;
      const th = h(
        'th',
        {
          class: [col.align === 'num' ? 'num' : '', sortable ? 'sortable' : '', col.className || ''].join(' ').trim(),
          scope: 'col',
          title: col.title,
          'aria-sort': active ? (sortState.dir === 1 ? 'ascending' : 'descending') : null,
          tabindex: sortable ? '0' : null,
        },
        col.label || '',
        sortable ? h('span', { class: 'sort', text: active ? (sortState.dir === 1 ? '▲' : '▼') : '' }) : null,
      );
      if (sortable) {
        const toggle = () => {
          sortState = active ? { key: col.key, dir: -sortState.dir } : { key: col.key, dir: 1 };
          render();
        };
        th.addEventListener('click', toggle);
        th.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } });
      }
      tr.append(th);
    }
    return h('thead', {}, tr);
  }

  function render() {
    const q = query.trim().toLowerCase();
    visible = data.filter((r) => filter(r) && (!q || searchText(r).toLowerCase().includes(q)));
    if (sortState) {
      const col = columns.find((c) => c.key === sortState.key);
      if (col) visible = [...visible].sort((a, b) => sortState.dir * compare(sortValue(col, a), sortValue(col, b)));
    }
    const body = h('tbody');
    if (!visible.length) {
      body.append(h('tr', {}, h('td', { colspan: String(columns.length), style: { padding: 0 } }, empty(q, data.length))));
    }
    for (const row of visible) {
      const tr = h('tr', {
        class: [onRowClick ? 'clickable' : '', rowClass ? rowClass(row) : ''].join(' ').trim(),
        dataset: { key: String(rowKey(row)) },
      });
      if (onRowClick) {
        tr.addEventListener('click', (e) => {
          if (e.target.closest('button, a, input, select')) return;
          onRowClick(row);
        });
      }
      for (const col of columns) {
        const content = col.render ? col.render(row) : row[col.key];
        tr.append(
          h(
            'td',
            { class: [col.align === 'num' ? 'num' : '', col.key === 'actions' ? 'actions' : '', col.className || ''].join(' ').trim() },
            content === null || content === undefined ? '' : content,
          ),
        );
      }
      body.append(tr);
    }
    const foot = footer ? footer(visible) : null;
    table.replaceChildren(...[renderHead(), body, foot ? h('tfoot', {}, foot) : null].filter(Boolean));
    wrap.dispatchEvent(new CustomEvent('table:rendered', { detail: { count: visible.length, total: data.length } }));
  }

  render();
  return {
    el: wrap,
    setRows(next) { data = next; render(); },
    setSearch(q) { query = q; render(); },
    setFilter(fn) { filter = fn; render(); },
    setColumns(next) { columns = next; render(); },
    get visible() { return visible; },
    get rows() { return data; },
    refresh: render,
  };
}
