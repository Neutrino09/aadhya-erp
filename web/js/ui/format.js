// Number and date formatting (Indian grouping: 12,34,567.00).
const inr2 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 2, maximumFractionDigits: 2 });
const inr0 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });

export const money = (v) => inr2.format(Number(v || 0));
export const money0 = (v) => inr0.format(Number(v || 0));
// Quantities are stored with 4 decimals, so show up to 4 (no trailing zeros).
export const num = (v, digits = 4) =>
  new Intl.NumberFormat('en-IN', { maximumFractionDigits: digits }).format(Number(v || 0));
export const signed = (v, digits = 4) => (Number(v) > 0 ? '+' : '') + num(v, digits);

// Compact rupees in lakh / crore for tiles and chart labels.
export function moneyShort(v) {
  const n = Number(v || 0);
  const abs = Math.abs(n);
  if (abs >= 1e7) return `₹${(n / 1e7).toFixed(2)} Cr`;
  if (abs >= 1e5) return `₹${(n / 1e5).toFixed(2)} L`;
  return money0(n);
}

function parseDate(iso) {
  if (!iso) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : new Date(iso);
}

export const date = (iso) =>
  iso ? parseDate(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '';

export const dateTime = (iso) =>
  iso
    ? new Date(iso).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    : '';

export const time = (d = new Date()) => d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

export function todayIso() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export const plural = (n, one, many = `${one}s`) => `${num(n, 0)} ${Number(n) === 1 ? one : many}`;
