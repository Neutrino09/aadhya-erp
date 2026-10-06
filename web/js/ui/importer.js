// Excel/CSV import: check the file first (nothing saved), then import.
import { api } from '../api.js';
import { openDialog } from './dialog.js';
import { button, h, strip } from './dom.js';
import { toast } from './toast.js';

/**
 * openImportDialog({ title, endpoint, help, options: [{ key, label, value }], summary(result) -> string,
 *                    warning(result, saved) -> string (optional, shown apart from the summary), onDone })
 */
export function openImportDialog({ title, endpoint, help, options = [], summary, warning, onDone }) {
  const file = h('input', { type: 'file', accept: '.xlsx,.xlsm,.csv', class: 'input', style: { paddingTop: '5px' } });
  const opts = options.map((o) => {
    const box = h('input', { type: 'checkbox', checked: o.value || false });
    return { ...o, box, el: h('label', { class: 'check' }, box, o.label) };
  });
  const result = h('div');
  let checked = null;

  const checkBtn = button('Check file', { kind: 'primary', onClick: () => run(true) });
  const importBtn = button('Import', { kind: 'primary', onClick: () => run(false) });
  importBtn.hidden = true;

  const dlg = openDialog({
    title,
    size: 'wide',
    body: h(
      'div',
      { style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
      h('p', { style: { margin: 0 }, class: 'ink-2', text: help }),
      h('div', { class: 'field' }, h('label', { class: 'field-label', text: 'Excel (.xlsx) or CSV file' }), file),
      opts.length ? h('div', { style: { display: 'flex', gap: '18px', flexWrap: 'wrap' } }, opts.map((o) => o.el)) : null,
      result,
    ),
    actions: [button('Cancel', { onClick: () => dlg.close() }), checkBtn, importBtn],
  });

  const reset = () => { checked = null; importBtn.hidden = true; checkBtn.hidden = false; result.replaceChildren(); };
  file.addEventListener('change', reset);
  opts.forEach((o) => o.box.addEventListener('change', reset));

  async function run(dryRun) {
    const chosen = file.files[0];
    if (!chosen) {
      result.replaceChildren(strip('error', 'Choose a file first.'));
      return;
    }
    const params = { dry_run: String(dryRun) };
    opts.forEach((o) => { params[o.key] = String(o.box.checked); });
    // While the file is checked or imported, it and the options can't change: an answer is always for the file shown.
    const lock = (on) => { file.disabled = on; opts.forEach((o) => { o.box.disabled = on; }); };
    dlg.setBusy(true);
    lock(true);
    try {
      const res = await api.upload(endpoint, chosen, params);
      if (res.error_count) {
        result.replaceChildren(
          strip(
            'error',
            `${res.error_count} row${res.error_count === 1 ? ' has' : 's have'} problems. Nothing was imported. Fix the file and check it again.`,
          ),
          h(
            'div',
            { class: 'table-wrap', style: { maxHeight: '260px', marginTop: '10px' } },
            h(
              'table',
              { class: 'data' },
              h('thead', {}, h('tr', {}, h('th', { class: 'num', text: 'Row' }), h('th', { text: 'Problem' }))),
              h('tbody', {}, res.errors.map((e) => h('tr', {}, h('td', { class: 'num', text: String(e.row) }), h('td', { text: e.message })))),
            ),
          ),
        );
        importBtn.hidden = true;
      } else if (dryRun) {
        checked = res;
        const warn = warning ? warning(res, false) : '';
        result.replaceChildren(...[strip('success', `File looks good: ${summary(res)}. Nothing is saved until you import.`),
          warn ? strip('warning', warn) : null].filter(Boolean));
        importBtn.hidden = false;
        checkBtn.hidden = true;
        importBtn.focus();
      } else {
        dlg.close();
        toast(`Imported: ${summary(res)}`);
        const warn = warning ? warning(res, true) : '';
        if (warn) toast(warn, { type: 'warning', timeout: 10000 });
        if (onDone) onDone(res);
      }
    } catch (err) {
      result.replaceChildren(strip('error', err.message));
    } finally {
      lock(false);
      dlg.setBusy(false);
    }
  }
  return dlg;
}
