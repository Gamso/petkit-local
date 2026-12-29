// What one entry of the live feed says to a person, and which entries belong on
// one line. The feed's own words (`web/hub.py`) stay one click away: every row
// opens on them, and the download holds nothing else.

// A heartbeat is not its own event kind — it is an `http` row whose summary
// names the endpoint. Both the row renderer and the download filter have to
// agree on that, so the test lives here and they share it.
const isHeartbeat = e => e.kind === 'http' && /heartbeat/.test(e.summary || '');

const endpoint = e =>
  ((e.detail && e.detail.path) || e.summary || '').split(' ')[0].split('/').pop();
// Endpoints a reader meets all day. Any other is shown by its own name.
const ENDPOINTS = {
  dev_state_report: 'sent its state',
  dev_upload_log_token: 'asked where to send its log',
  dev_device_info: 'asked for its settings',
  dev_schedule_get: 'asked for its schedule',
  dev_feed_get: 'asked for its feeding plan',
  dev_iot_device_info: 'asked how to reach MQTT',
  dev_signup: 'signed in',
  dev_ota_check: 'asked for a firmware update',
  dev_event_report: 'reported an event',
};
const UPLOAD = /upload_file_info|sts|oss/;

function http(e) {
  const d = e.detail || {};
  const name = endpoint(e);
  const refused = d.proxy && d.proxy.error;
  if (refused)
    return {
      type: 'problem',
      label: 'Problem',
      text: `PetKit's cloud refused ${name}: ${refused.code} ${refused.msg || ''}`.trim(),
    };
  if (Number(d.status) >= 400)
    return { type: 'problem', label: 'Problem', text: `${name} was answered ${d.status}` };
  if (isHeartbeat(e))
    return { type: 'heartbeat', label: 'Heartbeat', text: 'is there', group: 'heartbeat' };
  if (UPLOAD.test(name)) return { type: 'media', label: 'Media', text: name, group: 'media' };
  const label = name === 'dev_state_report' ? 'State' : 'Request';
  return { type: 'other', label, text: ENDPOINTS[name] || `asked for ${name}`, group: name };
}

function mqtt(e) {
  const topic = String((e.detail && e.detail.topic) || e.summary || '');
  const service = topic.match(/service\/(?:property\/)?([\w-]+)$/);
  if (service && service[1].endsWith('_reply'))
    return { type: 'command', label: 'Command', text: `confirmed ${service[1].slice(0, -6)}` };
  if (service)
    return {
      type: 'command',
      label: 'Command',
      text: `was sent ${service[1]}${e.detail && e.detail.origin ? ' by ' + e.detail.origin : ''}`,
    };
  if (topic.endsWith('property/post'))
    return { type: 'other', label: 'State', text: 'sent its state', group: 'state' };
  const event = topic.match(/event\/([\w-]+)\/post$/);
  if (event)
    return { type: 'other', label: 'Event', text: `reported ${event[1]}`, group: 'ev ' + event[1] };
  return { type: 'other', label: 'MQTT', text: e.summary || topic };
}

/**
 * `{type, label, text, group}` of one entry. `type` is the filter it falls
 * under; two neighbours of one device with the same `group` share a line, and
 * an entry without one always has its own: a problem or a command is never
 * folded away.
 */
function describe(e) {
  const text = String(e.summary || '');
  switch (e.kind) {
    case 'http':
      return http(e);
    case 'mqtt':
      return mqtt(e);
    case 'cmd':
      return /^expired/.test(text)
        ? { type: 'problem', label: 'Problem', text: 'command ' + text }
        : { type: 'command', label: 'Command', text: text.replace(/^-> (\w+): /, 'by $1: ') };
    case 'media':
      return { type: 'media', label: 'Media', text, group: 'media' };
    case 'event': {
      // The same event, once as the device sent it and once as it was stored.
      const name = text.split(' ')[0];
      return { type: 'other', label: 'Event', text: `reported ${name}`, group: 'ev ' + name };
    }
    case 'connect':
      return /^MQTT connect: .*\(ok\)$/.test(text)
        ? { type: 'other', label: 'Connection', text: 'connected over MQTT' }
        : /^MQTT connect|^offline/.test(text)
          ? { type: 'problem', label: 'Problem', text }
          : { type: 'other', label: 'Connection', text };
    case 'patcher':
      return /FAILED|ERROR/.test(text)
        ? { type: 'problem', label: 'Problem', text }
        : { type: 'other', label: 'Patch', text, group: 'patcher' };
    case 'blocked':
      return { type: 'problem', label: 'Blocked', text };
    case 'redact':
      return { type: 'other', label: 'Proxy', text, group: 'redact' };
    case 'devlog':
      return { type: 'other', label: 'Device log', text };
    default:
      return { type: 'other', label: e.kind, text };
  }
}

//: Two entries further apart than this are two moments, not one line.
const GROUP_GAP = 120;

/** Whether `e` continues `group`, whose newest entry is its last. */
function belongs(group, e, seen = describe(e)) {
  const last = group.entries[group.entries.length - 1];
  return (
    !!seen.group &&
    seen.group === group.seen.group &&
    e.device_id === last.device_id &&
    Math.abs(e.ts - last.ts) <= GROUP_GAP
  );
}

/** The line a group is shown as: what its entries add up to. */
function groupText({ entries, seen }) {
  if (seen.group !== 'media') return describe(entries[entries.length - 1]).text;
  const count = re => entries.filter(e => e.kind === 'media' && re.test(e.summary || '')).length;
  const [sent, ready] = [count(/^raw upload:/), count(/ ready:/)];
  const files = n => (n === 1 ? '1 file' : n + ' files');
  return (
    [sent && 'sent ' + files(sent), ready && files(ready) + ' ready to watch']
      .filter(Boolean)
      .join(', ') || 'described what it recorded'
  );
}

function logDetailText(dt) {
  // Not every log entry is an HTTP exchange — a redaction detail has no method
  // or status, and rendering "undefined undefined → undefined" for it is worse
  // than showing the object.
  if (dt && dt.topic) return mqttDetailText(dt);
  if (!dt || !dt.method) return JSON.stringify(dt, null, 2);
  const L = [];
  L.push(dt.method + ' ' + dt.path + ' → ' + dt.status);
  if (dt.headers && Object.keys(dt.headers).length) {
    L.push('');
    L.push('── Request headers ──');
    for (const k in dt.headers) L.push(k + ': ' + dt.headers[k]);
  }
  if (dt.query && Object.keys(dt.query).length) {
    L.push('');
    L.push('── Query ──');
    for (const k in dt.query) L.push(k + ' = ' + dt.query[k]);
  }
  if (dt.req_body) {
    L.push('');
    L.push('── Request body ──');
    L.push(pretty(dt.req_body));
  }
  if (dt.proxy) {
    const p = dt.proxy;
    L.push('');
    L.push('── Proxied to the real cloud ──');
    L.push(p.upstream);
    L.push(
      'status ' +
        p.status +
        (p.error ? '  ·  error ' + p.error.code + ' ' + (p.error.msg || '') : ''),
    );
    L.push(
      'served to the device: ' +
        (p.served === 'upstream' ? 'the cloud’s reply' : 'OUR reply (upstream unusable)'),
    );
    if (p.redactions && p.redactions.length) L.push('redacted: ' + p.redactions.join(', '));
    if (p.upstream_body) {
      L.push('');
      L.push('── What the cloud sent ──');
      L.push(pretty(p.upstream_body));
    }
  }
  if (dt.resp_body) {
    L.push('');
    L.push('── Sent to the device ──');
    L.push(pretty(dt.resp_body));
  }
  return L.join('\n');
}
// An MQTT frame: who it was between, which way it went, and what was in it.
// The summary line only has room for the tail of the topic, so the full one is
// repeated here.
function mqttDetailText(dt) {
  const L = [dt.direction || ''];
  if (dt.client) L.push('client: ' + dt.client);
  if (dt.origin) L.push('origin: ' + dt.origin);
  L.push(dt.topic);
  if (dt.payload) {
    L.push('');
    L.push('── Payload ──');
    L.push(pretty(dt.payload));
  }
  return L.join('\n');
}
function pretty(s) {
  try {
    return JSON.stringify(JSON.parse(s), null, 2);
  } catch (e) {
    return s;
  }
}
export { describe, belongs, groupText, isHeartbeat, logDetailText };
