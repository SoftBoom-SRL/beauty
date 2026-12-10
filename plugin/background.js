// Service worker del plugin «YouRang Collegamento Agenda» (v3: esecutore).
//
//   portale ──call──▶ plugin ──▶ scheda di Treatwell (API) ──▶ risposta ──▶ portale
//   Treatwell (canale in tempo reale, nella scheda) ──realtime──▶ portale
//
// Il plugin non sa cosa fare su Treatwell: lo decide il portale, che si aggiorna
// con un deploy. Qui ci sono solo collegamento, login, esecuzione e semaforo.

import { getSettings, setSettings, DEFAULT_PORTAL } from './lib/settings.js';
import { seal } from './lib/secret.js';
import { createPortal } from './lib/portal.js';
import { saveConfig } from './lib/config.js';
import { ensureTab, forgetAuth, getAuth, login, loginProblem, sendToTab, twCall } from './lib/treatwell.js';

const VERSION = chrome.runtime.getManifest().version;
const LOG_SIZE = 40;
// Pagine del portale da cui la dashboard può passare il codice di collegamento.
const PAIRING_ORIGINS = ['https://beauty.yourang.ai', 'http://localhost:5173'];

const status = {
  portal: 'off',
  portalError: '',
  treatwell: 'unknown',     // 'ok' | 'no_login' | 'bad_credentials' | 'wrong_venue' | 'unknown'
  treatwellError: '',
  treatwellUser: '',
  realtime: 'off',
  salonName: '',
  lastActivityAt: null,
};

async function log(entry) {
  const { activity = [] } = await chrome.storage.session.get('activity');
  activity.unshift({ at: new Date().toISOString(), ...entry });
  await chrome.storage.session.set({ activity: activity.slice(0, LOG_SIZE) });
}

function badge() {
  const ok = status.portal === 'connected' && status.treatwell === 'ok' && status.realtime === 'on';
  chrome.action.setBadgeText({ text: ok || status.portal === 'off' ? '' : '!' });
  chrome.action.setBadgeBackgroundColor({ color: '#cf222e' });
}

function setStatus(patch) {
  Object.assign(status, patch);
  badge();
}

async function treatwellState() {
  try {
    const a = await getAuth();
    return { logged_in: true, venue_id: a.venueId, user: a.email };
  } catch {
    return { logged_in: false };
  }
}

const portal = createPortal({
  getHello: async () => ({ type: 'hello', key: (await getSettings()).bridgeKey, version: VERSION, treatwell: await treatwellState() }),
  onState: (state, error) => setStatus({ portal: state, portalError: error }),
  onMessage: (msg) => handlePortal(msg).catch((e) => log({ what: 'errore', ok: false, detail: e.message })),
});

// ---- dal portale ----------------------------------------------------------------

async function handlePortal(msg) {
  if (msg.type === 'welcome') {
    await saveConfig(msg.config);
    await setSettings({ salonName: msg.salon?.name || '' });
    setStatus({ salonName: msg.salon?.name || '' });
    await startTreatwell();
  } else if (msg.type === 'call') {
    const res = await twCall(msg.method, msg.path, msg.query, msg.body);
    portal.send({ type: 'call_result', id: msg.id, ...res });
    status.lastActivityAt = new Date().toISOString();
    if (msg.method !== 'GET') {
      await log({ what: `${msg.method} ${msg.path.replace(/^\/venues\/\d+/, '')}`, ok: !res.error && res.status < 400, detail: res.error || `${res.status}` });
    }
    if (res.code === 'NOT_LOGGED_IN') setStatus({ treatwell: 'no_login' });
  } else if (msg.type === 'error' && msg.code === 'bad_key') {
    await setSettings({ bridgeKey: '' });
    setStatus({ portal: 'off', portalError: msg.message });
  } else if (msg.type === 'error' && msg.code === 'wrong_venue') {
    setStatus({ treatwell: 'wrong_venue', treatwellError: msg.message });
    await log({ what: 'gestionale', ok: false, detail: msg.message });
  }
}

// ---- Treatwell ------------------------------------------------------------------

let starting = null;

async function startTreatwell() {
  if (starting) return starting;
  starting = (async () => {
    try {
      const auth = await getAuth();
      setStatus({ treatwell: status.treatwell === 'wrong_venue' ? 'wrong_venue' : 'ok', treatwellUser: auth.email || '' });
      portal.send({ type: 'status', treatwell: { logged_in: true, venue_id: auth.venueId, user: auth.email } });
      const live = await sendToTab({ type: 'tw:mqtt:status' }).catch(() => null);
      if (live?.connected) {
        setStatus({ realtime: 'on' });
      } else {
        const res = await sendToTab({ type: 'tw:mqtt:start', auth: auth.token ? auth : null });
        if (!res?.ok && res?.code === 'NOT_LOGGED_IN') throw Object.assign(new Error(res.error), { code: 'NOT_LOGGED_IN' });
      }
    } catch (e) {
      setStatus({ treatwell: e.code === 'BAD_CREDENTIALS' ? 'bad_credentials' : 'no_login', treatwellError: e.message });
      portal.send({ type: 'status', treatwell: { logged_in: false } });
      await log({ what: 'gestionale', ok: false, detail: e.message });
    } finally {
      starting = null;
    }
  })();
  return starting;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (msg?.type === 'tw:realtime') {
    portal.send({ type: 'realtime', payload: msg.payload });
    status.lastActivityAt = new Date().toISOString();
    return false;
  }
  if (msg?.type === 'tw:mqtt:up') { setStatus({ realtime: 'on' }); return false; }
  if (msg?.type === 'tw:mqtt:down') {
    setStatus({ realtime: 'off' });
    if (msg.auth_expired) forgetAuth().then(startTreatwell);
    return false;
  }
  const reply = (p) => { p.then(sendResponse, (e) => sendResponse({ ok: false, error: e.message, code: e.code })); return true; };
  if (msg?.type === 'ui:status') return reply(uiStatus());
  if (msg?.type === 'ui:pair') return reply(pair(msg.code, msg.portalUrl));
  if (msg?.type === 'ui:login') return reply(saveLogin(msg.email, msg.password));
  if (msg?.type === 'ui:retry') return reply(restart());
  if (msg?.type === 'ui:openTreatwell') return reply(ensureTab().then(() => ({ ok: true })));
  if (msg?.type === 'ui:unpair') return reply(unpair());
  return false;
});

// La dashboard del portale, aperta in questo Chrome, passa il codice con un clic.
chrome.runtime.onMessageExternal.addListener((msg, sender, sendResponse) => {
  const origin = sender.origin || (sender.url ? new URL(sender.url).origin : '');
  if (!PAIRING_ORIGINS.includes(origin)) return false;
  // Il pannello del portale chiede se il plugin c'è, che versione è e se è collegato:
  // così guida passo per passo chi lo installa.
  if (msg?.type === 'ping') {
    getSettings().then((s) => sendResponse({
      ok: true, version: VERSION, paired: !!s.bridgeKey, salonName: s.salonName || '',
      treatwell: status.treatwell, realtime: status.realtime, portal: status.portal,
    }));
    return true;
  }
  if (msg?.type !== 'pair') return false;
  pair(msg.code, msg.api || DEFAULT_PORTAL).then(
    (r) => sendResponse({ ok: true, salon: r.salonName }),
    (e) => sendResponse({ ok: false, error: e.message }),
  );
  return true;
});

// ---- azioni dal popup --------------------------------------------------------

async function pair(code, portalUrl) {
  const base = (portalUrl || (await getSettings()).portalUrl || DEFAULT_PORTAL).replace(/\/$/, '');
  const res = await fetch(`${base}/api/treatwell/pair`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: String(code || '').trim() }),
  });
  const body = await res.json().catch(() => ({}));
  if (res.status === 404) throw new Error(`Il portale ${base} non ha ancora il collegamento agenda`);
  if (!res.ok) throw new Error(body.detail || body.message || `Il portale ${base} ha risposto ${res.status}`);
  await setSettings({ portalUrl: base, bridgeKey: body.key, wsUrl: body.ws_url || '', salonName: body.salon_name, enabled: true });
  setStatus({ treatwell: 'unknown', treatwellError: '' });
  await log({ what: 'collegato al portale', detail: body.salon_name });
  await restart();
  return { ok: true, salonName: body.salon_name };
}

async function saveLogin(email, password) {
  await forgetAuth();
  const auth = await login(email.trim(), password);
  await setSettings({ twEmail: email.trim(), twPasswordSealed: await seal(password) });
  setStatus({ treatwell: 'ok', treatwellUser: auth.email, treatwellError: '' });
  await log({ what: 'login gestionale', ok: true, detail: auth.email });
  await startTreatwell();
  return { ok: true, email: auth.email };
}

async function unpair() {
  portal.stop();
  await setSettings({ bridgeKey: '', wsUrl: '', salonName: '' });
  await sendToTab({ type: 'tw:mqtt:stop' }, { create: false }).catch(() => {});
  chrome.power.releaseKeepAwake();
  setStatus({ salonName: '', realtime: 'off' });
  return { ok: true };
}

async function restart() {
  const s = await getSettings();
  portal.stop();
  if (!s.enabled || !s.bridgeKey) {
    chrome.power.releaseKeepAwake();
    return { ok: true };
  }
  // Il computer non va in standby mentre il plugin tiene allineate le agende.
  chrome.power.requestKeepAwake('system');
  portal.start(s.portalUrl || DEFAULT_PORTAL, s.wsUrl);
  return { ok: true };
}

async function uiStatus() {
  const s = await getSettings();
  const { activity = [] } = await chrome.storage.session.get('activity');
  return {
    version: VERSION,
    paired: !!s.bridgeKey,
    salonName: s.salonName || status.salonName,
    hasCredentials: !!(s.twEmail && s.twPasswordSealed),
    twEmail: s.twEmail,
    portalUrl: s.portalUrl,
    loginProblem: loginProblem(),
    ...status,
    activity,
  };
}

// ---- avvio e sorveglianza ----------------------------------------------------

chrome.alarms.create('watchdog', { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(async (a) => {
  if (a.name !== 'watchdog') return;
  const s = await getSettings();
  if (!s.enabled || !s.bridgeKey) return;
  if (status.portal === 'off') await restart();
  else portal.ensure();
  if (status.portal === 'connected' && status.realtime !== 'on' && status.treatwell !== 'wrong_venue') startTreatwell();
});

chrome.runtime.onInstalled.addListener(() => restart());
chrome.runtime.onStartup.addListener(() => restart());
restart();
