import { onAction } from './delegate.js';
import { onRoute, go } from './route.js';
import { loadDevices } from './devices.js';
import { loadDeviceLogs } from './log.js';
import { loadTraffic } from './traffic.js';
import { loadPatchers } from './patchers.js';
import { loadSetup } from './setup.js';
import { loadProvision } from './provision.js';
import { loadTimeline } from './timeline.js';
import { loadPets } from './pets.js';

// Every page of the panel, and what refreshes it when it is shown.
const PAGES = {
  devices: loadDevices,
  timeline: loadTimeline,
  pets: loadPets,
  provision: loadProvision,
  patchers: loadPatchers,
  log: loadTraffic,
  devlogs: loadDeviceLogs,
  setup: loadSetup,
};
// Addresses the panel used to have, for a bookmark to one.
const MOVED = { capture: 'log' };
// Five entries in the bar for eight pages: these are reached from another one,
// whose entry stays lit. The technical pages share one, with a row of their own.
const UNDER = { provision: 'devices', log: 'patchers', devlogs: 'patchers' };

let shown = '';
onRoute(([first]) => {
  const asked = MOVED[first] || first;
  const page = PAGES[asked] ? asked : 'devices';
  const entry = UNDER[page] || page;
  document.querySelectorAll('#mainNav a, #toolNav a').forEach(a => {
    const on = a.dataset.tab === (a.closest('#mainNav') ? entry : page);
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  document.getElementById('toolNav').classList.toggle('hidden', entry !== 'patchers');
  for (const t of Object.keys(PAGES))
    document.getElementById('tab-' + t).classList.toggle('hidden', t !== page);
  // Moving between two devices is not opening the tab: `devices.js` draws that.
  if (page !== shown || page !== 'devices') PAGES[page]();
  if (page !== shown) window.scrollTo(0, 0);
  shown = page;
});

onAction('goto-tab', el => go(el.dataset.tab));
