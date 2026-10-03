// JSON API client. Every request carries the app header the server expects; the login cookie goes with it.
export class ApiError extends Error {
  constructor(message, status, data = {}) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

function setOnline(online) {
  document.dispatchEvent(new CustomEvent('aadhya:net', { detail: { online } }));
}

async function request(method, path, body, { raw = false } = {}) {
  const headers = { 'X-Requested-With': 'aadhya-erp', Accept: 'application/json' };
  let payload;
  if (body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, { method, headers, body: payload, credentials: 'same-origin' });
  } catch {
    setOnline(false);
    throw new ApiError("Can't reach the server. Check the network connection and try again.", 0);
  }
  setOnline(true);
  if (res.status === 204) return null;
  const type = res.headers.get('content-type') || '';
  if (!res.ok) {
    const data = type.includes('json') ? await res.json().catch(() => ({})) : {};
    const message =
      typeof data.detail === 'string' ? data.detail : data.detail?.message || `Something went wrong (error ${res.status})`;
    // Logged out (expired, logged out elsewhere, switched off) or still on a temporary password: the shell takes over.
    if (data.login_required) document.dispatchEvent(new CustomEvent('aadhya:login-required'));
    if (data.password_change_required) document.dispatchEvent(new CustomEvent('aadhya:password-required'));
    throw new ApiError(message, res.status, data);
  }
  if (raw) return res;
  return type.includes('json') ? res.json() : res.text();
}

export const api = {
  get: (path) => request('GET', path),
  post: (path, body = {}) => request('POST', path, body),
  put: (path, body = {}) => request('PUT', path, body),
  del: (path) => request('DELETE', path),
  upload(path, file, params = {}) {
    const form = new FormData();
    form.append('file', file);
    const query = new URLSearchParams(params).toString();
    return request('POST', query ? `${path}?${query}` : path, form);
  },
  async download(path, fallbackName = 'export.xlsx') {
    const res = await request('GET', path, undefined, { raw: true });
    const blob = await res.blob();
    const match = /filename="([^"]+)"/.exec(res.headers.get('content-disposition') || '');
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = match ? match[1] : fallbackName;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  },
};

// Tell every open screen that data changed, so it reloads.
export function notifyChanged(entity) {
  document.dispatchEvent(new CustomEvent('aadhya:changed', { detail: { entity } }));
}
