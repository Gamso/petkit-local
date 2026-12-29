const BASE = location.pathname.endsWith('/') ? location.pathname : location.pathname + '/';
// Never rejects, and never resolves to something a caller could mistake for
// data: a dead backend, an Ingress error page and a 500 all come back as the
// `{error}` shape the server answers failures with. Most call sites carry no
// `.catch`, so a rejection here leaves a tab showing "Loading…" forever.
const api = async (p, o) => {
  let r;
  try {
    r = await fetch(BASE + 'api/' + p, o);
  } catch (e) {
    return { error: e.message || 'network error' };
  }
  let body;
  try {
    body = await r.json();
  } catch (e) {
    return { error: r.ok ? 'malformed response' : 'HTTP ' + r.status };
  }
  if (r.ok) return body;
  return { error: (body && body.error) || 'HTTP ' + r.status };
};

// Markup escaping for the two entity-decoding contexts this file builds:
// TEXT nodes and DOUBLE-QUOTED attribute values. In both, an escaped string can
// no longer open a tag or close the attribute, so it lands as inert text.
// It is NOT enough for: unquoted attributes, URL schemes (a `javascript:` href
// survives escaping untouched), or anything the browser parses as CODE. That
// last case is why this file has no inline `on*=` handler attributes at all —
// see the delegation table below. Handler arguments travel in data-* attributes
// and are only ever read back as strings or JSON.parse'd, never evaluated.
const ESC_MAP = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
  '/': '&#x2F;',
};
const esc = s => (s == null ? '' : String(s)).replace(/[&<>"'\/]/g, c => ESC_MAP[c]);
const fmtTs = t => (t ? new Date(t * 1000).toLocaleTimeString() : '—');
//: Local calendar days between then and now: 0 today, 1 yesterday. Counted at
//: noon, so a day of 23 or 25 hours is still one.
function daysAgo(t) {
  const noon = d => new Date(d.getFullYear(), d.getMonth(), d.getDate(), 12);
  return Math.round((noon(new Date()) - noon(new Date(t * 1000))) / 86400000);
}
function relTime(t) {
  if (!t) return 'never';
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 2) return 'just now';
  if (s < 60) return s + 's ago';
  if (s < 3600) return Math.floor(s / 60) + ' min ago';
  const days = daysAgo(t);
  // Last evening is "10 hours ago" until it is a full half day away.
  if (days < 1 || s < 43200) {
    const h = Math.floor(s / 3600);
    return h + (h > 1 ? ' hours ago' : ' hour ago');
  }
  return days > 1 ? days + ' days ago' : 'yesterday';
}
const clock = t =>
  new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
// "Friday 25 December, 22:11": the panel's words are English, the clock is the
// browser's.
const dayAndTime = t =>
  new Date(t * 1000).toLocaleDateString('en-GB', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  }) +
  ', ' +
  clock(t);
function fmtBytes(n) {
  if (n == null) return '—';
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

// `navigator.clipboard` exists only in a secure context, and this panel is
// normally plain HTTP on the LAN — the same constraint that keeps Web Bluetooth
// off the Provision tab. So execCommand, deprecated as it is, is the path that
// actually runs here; the modern one is the exception, not the fallback.
function copyText(text) {
  if (!text) return;
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(
      () => toast('Copied'),
      () => toast('Could not copy — select it by hand'),
    );
    return;
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch (e) {
    ok = false;
  }
  document.body.removeChild(ta);
  toast(ok ? 'Copied' : 'Could not copy — select it by hand');
}

function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(t._t);
  t._t = setTimeout(() => t.classList.remove('show'), 2600);
}

export { BASE, api, esc, fmtTs, relTime, daysAgo, clock, dayAndTime, fmtBytes, copyText, toast };
