// Where the panel is, kept in the address: `#timeline`, `#devices/d198/camera`.
//
// The address is the one copy of it. A click changes the address and nothing
// else, and everything on screen follows from `onRoute` — which is what makes
// the browser's Back button, a reload and a bookmark all land where they should.
const WATCHERS = [];
const parts = () => (location.hash || '').replace(/^#/, '').split('/').filter(Boolean);
const onRoute = fn => WATCHERS.push(fn);
const routeChanged = () => WATCHERS.forEach(fn => fn(parts()));

// Asking for the page already shown is a request to refresh it: the address
// does not change, so the browser would say nothing.
function go(...to) {
  const next = '#' + to.join('/');
  if (location.hash === next) routeChanged();
  else location.hash = next;
}
window.addEventListener('hashchange', routeChanged);

export { parts, onRoute, routeChanged, go };
