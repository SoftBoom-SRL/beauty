import { DEFAULT_PORTAL, getSettings, setSettings } from './lib/settings.js';

const $ = (id) => document.getElementById(id);
const say = (t) => { $('saved').textContent = t; setTimeout(() => { $('saved').textContent = ''; }, 3000); };

const s = await getSettings();
$('portalUrl').value = s.portalUrl || DEFAULT_PORTAL;
$('enabled').checked = s.enabled;

$('savePortal').onclick = async () => {
  const value = $('portalUrl').value.trim() || DEFAULT_PORTAL;
  try {
    const u = new URL(value);
    const local = ['localhost', '127.0.0.1'].includes(u.hostname);
    if (u.protocol !== 'https:' && !local) throw new Error();
  } catch {
    say('Indirizzo non valido: deve iniziare con https:// (http:// solo per localhost).');
    return;
  }
  await setSettings({ portalUrl: value.replace(/\/$/, ''), bridgeKey: '', wsUrl: '', salonName: '' });
  await chrome.runtime.sendMessage({ type: 'ui:unpair' });
  say('Salvato. Ricollega il plugin dal portale.');
};

$('unpair').onclick = async () => {
  await chrome.runtime.sendMessage({ type: 'ui:unpair' });
  say('Scollegato. Per ricollegarlo usa il portale.');
};

$('enabled').onchange = async () => {
  await setSettings({ enabled: $('enabled').checked });
  await chrome.runtime.sendMessage({ type: 'ui:retry' });
  say($('enabled').checked ? 'Plugin acceso.' : 'Plugin spento.');
};
