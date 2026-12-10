// JSON API + live stream. A 401 anywhere sends the app to the sign-in page.
import {t} from './i18n.js';
export class ApiError extends Error {
  constructor(status, body) { super(body?.error || `HTTP ${status}`); this.status = status; this.body = body || {}; }
}
let onAuthLost = () => {};
export const setAuthLost = f => (onAuthLost = f);

// fetch() rejects with a bare "Failed to fetch" when the server is down or the connection drops: say so plainly
export async function send(url, opts) {
  try { return await fetch(url, {credentials: 'same-origin', ...opts}); }
  catch (e) { throw new ApiError(0, {error: t('err.offline')}); }
}

export async function api(path, body, method) {
  const r = await send('/api/' + path, {
    method: method || (body === undefined ? 'GET' : 'POST'),
    headers: body === undefined ? {} : {'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let j = null;
  try { j = await r.json(); } catch (e) { /* empty body */ }
  if (!r.ok) {
    if (r.status === 401 && !path.startsWith('login') && !path.startsWith('me')) onAuthLost();
    throw new ApiError(r.status, j);
  }
  return j;
}

// Server-sent events for one job; EventSource reconnects by itself, we report the connection state.
export function stream(job, on) {
  const es = new EventSource(`/api/job/${encodeURIComponent(job)}/stream`);
  es.onopen = () => on({type: 'conn', ok: true});
  es.onerror = () => on({type: 'conn', ok: false});
  es.onmessage = e => { try { on(JSON.parse(e.data)); } catch (x) { /* ignore malformed */ } };
  return es;
}
