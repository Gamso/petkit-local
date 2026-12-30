import { api, esc, toast } from './core.js';
import { onAction } from './delegate.js';

// ---------------- Settings → PetKit cloud: the owner's PetKit account ----------------
// Used for one question PetKit answers no device: whether a Bluetooth
// fountain's firmware is current. The password is sent once and never read
// back; the server only says whether an account is set.
const guessedCountry = () => {
  const m = /-([A-Za-z]{2})$/.exec(navigator.language || '');
  return m ? m[1].toUpperCase() : '';
};

function render(a) {
  const v = document.getElementById('petkitAccountView');
  if (!v) return;
  if (a.error) {
    v.innerHTML = `<h3>PetKit account</h3><p class="sub mut">${esc(a.error)}</p>`;
    return;
  }
  v.innerHTML = `<h3>PetKit account ${a.set ? '<span class="badge ok">set</span>' : '<span class="badge">not set</span>'}</h3>
    <p class="sub">Only for <b>Check for updates</b> on a Bluetooth fountain, which PetKit answers to nobody else. It is used when you press that button, and never otherwise.</p>
    <p class="sub">PetKit keeps one session per account, so a check can sign you out of its own app. A second PetKit account that your home is shared with may avoid that.</p>
    <div style="display:grid;gap:10px;max-width:420px">
      <label class="mut">Email<input id="paUser" type="email" autocomplete="off" value="${esc(a.username)}" style="display:block;width:100%;margin-top:4px"></label>
      <label class="mut">Password<input id="paPwd" type="password" autocomplete="new-password" placeholder="${a.set ? 'unchanged' : ''}" style="display:block;width:100%;margin-top:4px"></label>
      <label class="mut">Country of the account, two letters<input id="paCountry" maxlength="2" value="${esc(a.country || guessedCountry())}" placeholder="FR" style="display:block;width:70px;margin-top:4px;text-transform:uppercase"></label>
    </div>
    <div style="margin-top:12px"><button class="act" data-action="petkit-account-save">Save</button>${a.set ? '<button class="act" data-action="petkit-account-forget">Remove account</button>' : ''}</div>
    <p class="sub" style="margin-top:10px">Kept in petkit-local's data folder, and so in its backups, in a form that is enough to sign in. It is never shown again.</p>`;
}

async function loadPetkitAccount() {
  render(await api('petkit-account'));
}

onAction('petkit-account-save', async () => {
  const value = id => document.getElementById(id).value;
  const r = await api('petkit-account', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username: value('paUser'),
      password: value('paPwd'),
      country: value('paCountry'),
    }),
  });
  if (r.error) return toast('Error: ' + r.error);
  toast('Saved. It is tried at the next check');
  render(r);
});
onAction('petkit-account-forget', async () => {
  if (!confirm('Remove your PetKit account from petkit-local?')) return;
  const r = await api('petkit-account', { method: 'DELETE' });
  if (r.error) return toast('Error: ' + r.error);
  toast('Removed');
  render(r);
});

export { loadPetkitAccount };
