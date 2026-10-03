// Cached reference data (units, categories, custom columns).
import { api } from './api.js';

let metaPromise;
const fieldCache = {};

export const store = {
  meta(force = false) {
    if (!metaPromise || force) metaPromise = api.get('/api/meta');
    return metaPromise;
  },
  async fields(entity, { all = false } = {}) {
    if (!fieldCache[entity]) fieldCache[entity] = api.get(`/api/fields?entity=${entity}`);
    const list = await fieldCache[entity];
    return all ? list : list.filter((f) => f.active);
  },
  invalidateFields(entity) {
    delete fieldCache[entity];
  },
};

document.addEventListener('aadhya:changed', (e) => {
  if (['part', 'parts'].includes(e.detail?.entity)) metaPromise = null; // categories/units may have changed
});
