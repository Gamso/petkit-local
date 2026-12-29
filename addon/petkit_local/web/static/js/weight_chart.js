import { esc } from './core.js';

// A pet's weight over the last month: one point per day it was weighed, the
// median of that day's visits, because a single visit can be off by a paw.
// One series, so no legend: the figure above it is its latest value.
const DAY = 86400;
const W = 300,
  H = 52,
  PAD = 7;
//: A smaller range than this, in grams, is noise and must not look like a slope.
const MIN_SPAN = 400;

const median = xs => {
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

/** `[[ts, grams], …]`, oldest first, as `[{ts, g}, …]`, one per local day. */
function daily(weights) {
  const days = new Map();
  for (const [ts, g] of weights) {
    const key = new Date(ts * 1000).toDateString();
    if (!days.has(key)) days.set(key, { ts, all: [] });
    days.get(key).all.push(g);
  }
  return [...days.values()].map(d => ({ ts: d.ts, g: median(d.all) }));
}

const kg = g => (g / 1000).toFixed(2) + ' kg';
const dayName = ts =>
  new Date(ts * 1000).toLocaleDateString([], { day: 'numeric', month: 'short' });

/** "+0.12 kg since 3 Dec", or nothing when two days cannot be compared. */
function changeText(points) {
  if (points.length < 2) return '';
  const [first, last] = [points[0], points[points.length - 1]];
  const diff = last.g - first.g;
  if (Math.abs(diff) < 50) return `stable since ${dayName(first.ts)}`;
  return `${diff > 0 ? '+' : '−'}${kg(Math.abs(diff))} since ${dayName(first.ts)}`;
}

function weightChart(points, now = Date.now() / 1000) {
  if (points.length < 2) return '';
  const values = points.map(p => p.g);
  const [low, high] = [Math.min(...values), Math.max(...values)];
  const middle = (low + high) / 2;
  const span = Math.max(high - low, MIN_SPAN);
  const from = now - 30 * DAY;
  const x = p => PAD + ((p.ts - from) / (30 * DAY)) * (W - 2 * PAD);
  const y = p => H / 2 - ((p.g - middle) / span) * (H - 2 * PAD);
  const at = points.map(p => [x(p).toFixed(1), y(p).toFixed(1)]);
  const last = at[at.length - 1];
  // Each day's target reaches halfway to its neighbours, over the full height.
  const edge = i => (Number(at[i][0]) + Number(at[i + 1][0])) / 2;
  const hits = points
    .map((p, i) => {
      const left = i ? edge(i - 1) : 0;
      const right = i < points.length - 1 ? edge(i) : W;
      return `<g><rect x="${left.toFixed(1)}" y="0" width="${(right - left).toFixed(1)}" height="${H}"/><circle cx="${at[i][0]}" cy="${at[i][1]}" r="4"/><title>${esc(dayName(p.ts))}: ${kg(p.g)}</title></g>`;
    })
    .join('');
  return `<svg class="weight-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Weight over the last 30 days, from ${kg(points[0].g)} to ${kg(points[points.length - 1].g)}, lowest ${kg(low)}, highest ${kg(high)}">
    <polyline points="${at.map(p => p.join()).join(' ')}"/>
    <circle class="end" cx="${last[0]}" cy="${last[1]}" r="4.5"/>
    <g class="hits">${hits}</g></svg>
    <div class="weight-scale mut"><span>30 days ago</span><span>${kg(low)} – ${kg(high)}</span><span>today</span></div>`;
}

export { daily, weightChart, changeText };
