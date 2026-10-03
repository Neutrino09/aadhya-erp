// Dashboard charts (plain SVG/HTML, no library).
// Status colors carry meaning (in stock / low / critical / out) and always come with a label.
// Single-series bars use one color; values are labelled at the bar tip and repeated in a table view.
import { h } from './dom.js';
import { num } from './format.js';

const NS = 'http://www.w3.org/2000/svg';
const svgEl = (tag, attrs = {}) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
};

let tip;
function showTip(event, title, value) {
  if (!tip) {
    tip = h('div', { class: 'chart-tip', role: 'tooltip' });
    document.body.append(tip);
  }
  tip.replaceChildren(h('b', { text: value }), h('span', { text: title }));
  tip.hidden = false;
  const x = event.clientX ?? event.target.getBoundingClientRect().right;
  const y = event.clientY ?? event.target.getBoundingClientRect().top;
  tip.style.left = `${Math.min(x + 14, window.innerWidth - tip.offsetWidth - 8)}px`;
  tip.style.top = `${Math.max(8, y - tip.offsetHeight - 10)}px`;
}
function hideTip() { if (tip) tip.hidden = true; }

export const STATUS = [
  { key: 'ok', label: 'In stock', color: 'var(--good)' },
  { key: 'low', label: 'Low', color: 'var(--warn)' },
  { key: 'critical', label: 'Critical', color: 'var(--serious)' },
  { key: 'out', label: 'Out of stock', color: 'var(--crit)' },
];

/** 100% bar of parts by stock status, with a clickable legend that doubles as the table view. */
export function stockHealth(counts, onPick) {
  const total = STATUS.reduce((s, x) => s + (counts[x.key] || 0), 0);
  const bar = h('div', { class: 'health-bar', role: 'img', 'aria-label': STATUS.map((s) => `${s.label} ${counts[s.key] || 0}`).join(', ') });
  for (const s of STATUS) {
    const n = counts[s.key] || 0;
    if (!n) continue;
    const seg = h('div', {
      class: 'health-seg',
      style: { flex: String(n), background: s.color },
      tabindex: '0',
      onclick: () => onPick && onPick(s.key),
    });
    const label = `${s.label}: ${n} of ${total} parts`;
    seg.addEventListener('pointermove', (e) => showTip(e, s.label, `${n} of ${total} parts`));
    seg.addEventListener('pointerleave', hideTip);
    seg.addEventListener('focus', (e) => showTip(e, s.label, label));
    seg.addEventListener('blur', hideTip);
    bar.append(seg);
  }
  if (!total) bar.append(h('div', { class: 'health-seg', style: { flex: '1', background: 'var(--surface-3)' } }));
  const legend = h(
    'div',
    { class: 'legend' },
    STATUS.map((s) =>
      h(
        'button',
        { class: 'legend-item', type: 'button', onclick: () => onPick && onPick(s.key), title: `Show ${s.label.toLowerCase()} parts` },
        h('span', { class: 'legend-key' }, h('i', { style: { background: s.color } }), s.label),
        h('span', { class: 'legend-val' }, num(counts[s.key] || 0, 0), h('small', { text: total ? `${Math.round(((counts[s.key] || 0) / total) * 100)}%` : '' })),
      ),
    ),
  );
  return h('div', {}, bar, legend);
}

/** Horizontal bar chart for one measure across categories (sorted by the caller). */
export function barChart(data, { format = (v) => num(v), labelWidth = 130, rowHeight = 30, barHeight = 16, width = 560 } = {}) {
  const max = Math.max(...data.map((d) => d.value), 0);
  const plotW = width - labelWidth - 90;
  const height = data.length * rowHeight + 24;
  const svg = svgEl('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': data.map((d) => `${d.label} ${format(d.value)}`).join(', ') });

  // gridlines at clean steps
  const steps = niceTicks(max);
  for (const t of steps) {
    const x = labelWidth + (max ? (t / steps[steps.length - 1]) * plotW : 0);
    svg.append(svgEl('line', { class: 'gridline', x1: x, x2: x, y1: 0, y2: height - 22 }));
    const tl = svgEl('text', { x, y: height - 6, 'text-anchor': 'middle', 'font-size': '11' });
    tl.textContent = format(t);
    svg.append(tl);
  }
  svg.append(svgEl('line', { class: 'baseline', x1: labelWidth, x2: labelWidth, y1: 0, y2: height - 22 }));

  const scaleMax = steps[steps.length - 1] || 1;
  data.forEach((d, i) => {
    const y = i * rowHeight + (rowHeight - barHeight) / 2;
    const w = Math.max(d.value > 0 ? 3 : 0, (d.value / scaleMax) * plotW);
    const g = svgEl('g', { class: 'bar-row', tabindex: '0' });
    const label = svgEl('text', { x: labelWidth - 10, y: y + barHeight / 2 + 4, 'text-anchor': 'end' });
    label.textContent = d.label.length > 18 ? `${d.label.slice(0, 17)}…` : d.label;
    // bar: square at the baseline, 4px rounded data end
    const r = Math.min(4, w / 2);
    const path = svgEl('path', {
      class: 'bar',
      d: w > 0
        ? `M${labelWidth},${y} H${labelWidth + w - r} Q${labelWidth + w},${y} ${labelWidth + w},${y + r} V${y + barHeight - r} Q${labelWidth + w},${y + barHeight} ${labelWidth + w - r},${y + barHeight} H${labelWidth} Z`
        : '',
    });
    const val = svgEl('text', { class: 'val', x: labelWidth + w + 8, y: y + barHeight / 2 + 4 });
    val.textContent = format(d.value);
    const hit = svgEl('rect', { class: 'bar-hit', x: 0, y: i * rowHeight, width, height: rowHeight });
    g.append(hit, label, path, val);
    g.addEventListener('pointermove', (e) => showTip(e, d.label, format(d.value)));
    g.addEventListener('pointerleave', hideTip);
    g.addEventListener('focus', (e) => showTip(e, d.label, format(d.value)));
    g.addEventListener('blur', hideTip);
    svg.append(g);
  });
  return h('div', { class: 'barchart' }, svg);
}

function niceTicks(max) {
  if (!max) return [0];
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const ticks = [];
  for (let t = 0; t <= max + step * 0.999; t += step) ticks.push(Math.round(t * 100) / 100);
  return ticks;
}

/** Stock vs level meter (fill carries severity). */
export function meter(qty, level, status) {
  const pct = level > 0 ? Math.max(0, Math.min(1, qty / level)) : qty > 0 ? 1 : 0;
  return h('div', { class: `meter ${status}`, title: `${num(qty)} of ${num(level)}` }, h('i', { style: { width: `${Math.round(pct * 100)}%` } }));
}
