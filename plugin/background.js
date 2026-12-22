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
import {
  LOGIN_LOST, TW_ORIGIN, dropOldAuth, ensureTab, forgetAuth, getAuth, liveChannel, login, loginProblem, sendToTab, stopChannels, twCall,
} from './lib/treatwell.js';

const VERSION = chrome.runtime.getManifest().version;
const LOG_SIZE = 40;
// Il portale non aspetta il saluto all'infinito, e il login può volere mezzo minuto: oltre
// questi si saluta senza, e si dice quando c'è.
const HELLO_MS = 5000;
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
  // Lo stesso errore a ogni controllo è una riga sola, con l'ora dell'ultima volta: le altre si leggono ancora.
  if (entry.ok === false && activity[0]?.what === entry.what && activity[0].detail === entry.detail) activity.shift();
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

// ---- che cosa sa il portale del login ----------------------------------------

// Per il portale siamo dentro il gestionale? Glielo dicono il saluto e gli `status`.
let told = false;

const loginState = (auth) => (auth ? { logged_in: true, venue_id: auth.venueId, user: auth.email } : { logged_in: false });

/** Lo dice al portale. Dopo ogni «siamo dentro» il portale legge che cosa è cambiato sul gestionale dall'ultima volta. */
function tell(auth) {
  told = portal.send({ type: 'status', treatwell: loginState(auth) }) && !!auth;
}

async function hello() {
  const auth = await Promise.race([getAuth().catch(() => null), new Promise((done) => { setTimeout(done, HELLO_MS); })]);
  // La sessione della pagina può essere scaduta senza che la pagina lo sappia: la prova `enter`, subito dopo.
  const treatwell = loginState(auth?.token || status.treatwell === 'ok' ? auth : null);
  told = treatwell.logged_in;
  return { type: 'hello', key: (await getSettings()).bridgeKey, version: VERSION, treatwell };
}

const portal = createPortal({
  getHello: hello,
  onState: (state, error) => setStatus({ portal: state, portalError: error }),
  onMessage: (msg) => handlePortal(msg).catch((e) => log({ what: 'errore', ok: false, detail: e.message })),
});

// ---- dal portale ----------------------------------------------------------------

async function handlePortal(msg) {
  if (msg.type === 'welcome') {
    refused = null;   // a ogni collegamento si riprova: il portale può aver cambiato idea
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
    if (LOGIN_LOST.includes(res.code)) await loginLost(res.error, res.code);
  } else if (msg.type === 'error' && msg.code === 'bad_key') {
    await unpair();
  } else if (msg.type === 'error' && msg.code === 'wrong_venue') {
    refused = { venueId: (await getAuth()).venueId, message: msg.message };
    await wrongVenue();
    await log({ what: 'gestionale', ok: false, detail: msg.message });
  }
}

// ---- Treatwell ------------------------------------------------------------------

let starting = null;
// Il salone del gestionale che il portale ha rifiutato: finché il login è quello non si insiste.
let refused = null;

/** Il login non c'è più, e il portale deve saperlo: continuava a chiedere, consumando i
 *  tentativi di ogni operazione in coda (06-21 della revisione del 22/12/2026). */
async function loginLost(message, code) {
  setStatus({ treatwell: code === 'BAD_CREDENTIALS' ? 'bad_credentials' : 'no_login', treatwellError: message });
  if (told) tell(null);
  await log({ what: 'gestionale', ok: false, detail: message });
}

async function wrongVenue() {
  setStatus({ treatwell: 'wrong_venue', treatwellError: refused.message, realtime: 'off' });
  await stopChannels();
}

/** Login e canale in tempo reale. Quello che non riesce adesso lo riprova `watch`. */
function startTreatwell() {
  starting ??= enter()
    .catch((e) => (LOGIN_LOST.includes(e.code) ? loginLost(e.message, e.code) : log({ what: 'gestionale', ok: false, detail: e.message })))
    .finally(() => { starting = null; });
  return starting;
}

async function enter() {
  const auth = await getAuth();
  if (auth.venueId === refused?.venueId) { await wrongVenue(); return; }
  if (!auth.token && status.treatwell !== 'ok') {
    const res = await twCall('GET', `/venues/${auth.venueId}.json`);
    if (LOGIN_LOST.includes(res.code)) { await loginLost(res.error, res.code); return; }
  }
  setStatus({ treatwell: 'ok', treatwellError: '', treatwellUser: auth.email || '' });
  tell(auth);
  if (await liveChannel()) { setStatus({ realtime: 'on' }); return; }
  await sendToTab({ type: 'tw:mqtt:start', auth: auth.token ? auth : null });
}

/** Il canale in tempo reale è vivo? Lo si chiede alla scheda del gestionale.
 *
 *  Il canale vive lì, e se la reception ricarica la scheda o la chiude muore senza dirlo a
 *  nessuno. Qui ci si fidava dell'ultima notizia: nessuna prenotazione entrava più in agenda,
 *  col semaforo verde (06-01 della revisione del 22/12/2026). */
async function watch() {
  if (status.portal !== 'connected') return;
  const alive = await liveChannel();
  setStatus({ realtime: alive ? 'on' : 'off' });
  // Finché il canale non parte lo si ridice al portale a ogni giro, e lui legge intanto le novità.
  if (!alive || !told || status.treatwell !== 'ok') await startTreatwell();
}

/** Il canale è su, per la prima volta o di nuovo: il portale recupera ciò che è successo mentre non c'era. */
async function channelUp(tabId) {
  setStatus({ realtime: 'on' });
  if (status.treatwell === 'ok') tell(await getAuth());
  await stopChannels({ except: tabId });
}

chrome.tabs.onUpdated.addListener((id, info, tab) => {
  if (info.status === 'complete' && tab.url?.startsWith(`${TW_ORIGIN}/`)) watch();
});
chrome.tabs.onRemoved.addListener(async () => {
  // Chiusa quella del canale? Il semaforo lo dice subito; a riaprirla pensa il prossimo controllo.
  if (status.realtime === 'on' && !(await liveChannel())) setStatus({ realtime: 'off' });
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (msg?.type === 'tw:realtime') {
    portal.send({ type: 'realtime', payload: msg.payload });
    status.lastActivityAt = new Date().toISOString();
    return false;
  }
  if (msg?.type === 'tw:mqtt:up') { channelUp(sender.tab.id).catch(() => {}); return false; }
  if (msg?.type === 'tw:mqtt:down') {
    setStatus({ realtime: 'off' });
    if (msg.auth_expired) dropOldAuth();
    return false;
  }
  const reply = (p) => { p.then(sendResponse, (e) => sendResponse({ ok: false, error: e.message, code: e.code })); return true; };
  if (msg?.type === 'ui:status') return reply(uiStatus());
  if (msg?.type === 'ui:pair') return reply(pair(msg.code, msg.portalUrl));
  if (msg?.type === 'ui:login') return reply(saveLogin(msg.email, msg.password));
  if (msg?.type === 'ui:retry') return reply(restart());
  if (msg?.type === 'ui:openTreatwell') return reply(ensureTab().then((id) => chrome.tabs.update(id, { active: true })).then(() => ({ ok: true })));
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
  refused = null;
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
  await stopChannels();
  chrome.power.releaseKeepAwake();
  setStatus({ salonName: '', realtime: 'off' });
  return { ok: true };
}

async function restart() {
  const s = await getSettings();
  portal.stop();
  refused = null;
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
  await watch();
});

chrome.runtime.onInstalled.addListener(() => restart());
chrome.runtime.onStartup.addListener(() => restart());
restart();
