// Treatwell dal service worker: scheda, login e chiamate. Le chiamate le esegue
// lo script nella scheda di pro.treatwell.it, con l'origine della pagina; qui si
// decide solo con quale login (quello del plugin, rifatto da solo se cade, o in
// mancanza quello della pagina) e si ritenta una volta dopo un nuovo login.

import { getSettings } from './settings.js';
import { unseal } from './secret.js';
import { currentConfig } from './config.js';

export const TW_ORIGIN = 'https://pro.treatwell.it';
/** Il login al gestionale non c'è: finché non si rientra non riesce nessuna chiamata. */
export const LOGIN_LOST = ['NOT_LOGGED_IN', 'BAD_CREDENTIALS', 'LOGIN_FAILED'];
const MIN_GAP_MS = 150;
const LOGIN_PAUSE_MS = 10 * 60 * 1000;
// Un login più recente di così non è scaduto: se il canale lo rifiuta, il problema è un altro.
const FRESH_LOGIN_MS = 5 * 60 * 1000;
// Quanto si aspetta la scheda: per un lavoro, e per una domanda.
const WORK_MS = 40000;
const ASK_MS = 5000;

export class TreatwellError extends Error {
  constructor(message, code = 'ERROR') {
    super(message);
    this.code = code;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const allTabs = () => chrome.tabs.query({ url: `${TW_ORIGIN}/*` });

async function findTab() {
  const tabs = await allTabs();
  tabs.sort((a, b) => Number(a.discarded) - Number(b.discarded) || Number(b.status === 'complete') - Number(a.status === 'complete'));
  return tabs[0] || null;
}

function waitComplete(tabId, timeoutMs = 30000) {
  return new Promise((resolve) => {
    const done = () => { chrome.tabs.onUpdated.removeListener(listener); clearTimeout(timer); resolve(); };
    const listener = (id, info) => { if (id === tabId && info.status === 'complete') done(); };
    const timer = setTimeout(done, timeoutMs);
    chrome.tabs.onUpdated.addListener(listener);
    chrome.tabs.get(tabId).then((t) => t.status === 'complete' && done(), done);
  });
}

let opening = null;

async function openTab() {
  const tab = await chrome.tabs.create({ url: `${TW_ORIGIN}/agenda`, pinned: true, active: false });
  await waitComplete(tab.id);
  return tab;
}

/** La scheda di Treatwell: se manca la apre fissata e in secondo piano, e non la lascia sospendere. */
export async function ensureTab() {
  let tab = await findTab();
  if (!tab) {
    // Finché non ha cominciato a caricare non si trova: chi la cercava intanto ne apriva un'altra.
    opening ??= openTab().finally(() => { opening = null; });
    tab = await opening;
  }
  if (tab.discarded) {
    await chrome.tabs.reload(tab.id);
    await waitComplete(tab.id);
  }
  if (tab.autoDiscardable) chrome.tabs.update(tab.id, { autoDiscardable: false }).catch(() => {});
  return tab.id;
}

/** Un messaggio alla scheda, con un limite: ferma (un avviso aperto, Chrome che la congela) non risponde, e bloccava tutto. */
function deliver(tabId, msg, ms) {
  return Promise.race([
    chrome.tabs.sendMessage(tabId, msg),
    sleep(ms).then(() => { throw new TreatwellError('La scheda del gestionale non risponde', 'NO_RESPONSE'); }),
  ]);
}

/** Mette lo script del plugin in una scheda che non ce l'ha: era aperta da prima dell'installazione o di un aggiornamento. */
async function loadScript(tabId) {
  const load = () => chrome.scripting.executeScript({ target: { tabId }, files: ['vendor/paho-mqtt.js', 'lib/rules.js', 'content.js'] });
  try {
    await load();
  } catch (e) {
    // Il computer si è acceso prima della rete: resta la pagina d'errore di Chrome, e lì gli script non entrano.
    if (!/error page/.test(e.message)) throw e;
    await chrome.tabs.reload(tabId);
    await waitComplete(tabId);
    await load().catch(() => { throw new TreatwellError('Il gestionale non si apre: controlla la connessione a internet', 'NO_RESPONSE'); });
  }
}

export async function sendToTab(msg) {
  const tabId = await ensureTab();
  const full = { ...msg, cfg: msg.cfg || (await currentConfig()) };
  try {
    return await deliver(tabId, full, WORK_MS);
  } catch (e) {
    if (e.code) throw e;
    // Si rimanda solo quello che non è mai arrivato. Con la scheda ricaricata a metà la prenotazione
    // può essere già fatta: rimandandola se ne facevano due. Il portale, senza risposta, va a vedere.
    if (!/Receiving end does not exist/.test(e.message)) throw new TreatwellError('La scheda del gestionale si è chiusa a metà', 'NO_RESPONSE');
    await loadScript(tabId);
    return deliver(tabId, full, WORK_MS);
  }
}

// ---- canale in tempo reale ----------------------------------------------------

/** Una domanda a una scheda; null se non risponde (sta caricando, è ferma). */
async function ask(tab, msg) {
  return deliver(tab.id, { ...msg, cfg: await currentConfig() }, ASK_MS).catch(() => null);
}

/** La scheda in cui il canale in tempo reale è vivo davvero, o null. Lo dice la scheda. */
export async function liveChannel() {
  for (const tab of await allTabs()) {
    if ((await ask(tab, { type: 'tw:mqtt:status' }))?.connected) return tab.id;
  }
  return null;
}

/** Spegne il canale in tutte le schede tranne una: due canali direbbero ogni cosa due volte. */
export async function stopChannels({ except = null } = {}) {
  const others = (await allTabs()).filter((tab) => tab.id !== except);
  await Promise.all(others.map((tab) => ask(tab, { type: 'tw:mqtt:stop' })));
}

// ---- login ------------------------------------------------------------------

let auth = null;
let loginPausedUntil = 0;
let lastLoginError = '';

async function saveAuth(value) {
  auth = value;
  if (value) await chrome.storage.session.set({ twAuth: value });
  else await chrome.storage.session.remove('twAuth');
}

export async function login(email, password) {
  const res = await sendToTab({ type: 'tw:login', email, password });
  if (!res?.ok) {
    throw new TreatwellError(res?.error || 'Accesso al gestionale non riuscito', res?.status === 401 || res?.status === 422 ? 'BAD_CREDENTIALS' : 'LOGIN_FAILED');
  }
  loginPausedUntil = 0;
  const value = { token: res.token, email: res.email, venueId: res.venueId, userName: res.userName, at: Date.now() };
  await saveAuth(value);
  return value;
}

let entering = null;

/** Chi ha bisogno del login mentre lo si sta già facendo aspetta quello: non se ne fanno due. */
function loginWithSaved() {
  entering ??= enterWithSaved().finally(() => { entering = null; });
  return entering;
}

async function enterWithSaved() {
  const { twEmail, twPasswordSealed } = await getSettings();
  if (!twEmail || !twPasswordSealed) return null;
  if (Date.now() < loginPausedUntil) throw new TreatwellError(lastLoginError, 'BAD_CREDENTIALS');
  try {
    const password = await unseal(twPasswordSealed).catch(() => {
      throw new TreatwellError('La password salvata non si legge più: reinseriscila', 'BAD_CREDENTIALS');
    });
    return await login(twEmail, password);
  } catch (e) {
    // Dopo un rifiuto non si riprova a raffica: le credenziali sono sbagliate.
    if (e.code === 'BAD_CREDENTIALS') {
      loginPausedUntil = Date.now() + LOGIN_PAUSE_MS;
      lastLoginError = e.message;
    }
    throw e;
  }
}

/** Il login da usare: quello del plugin (rifatto se serve), altrimenti la sessione della pagina. */
export async function getAuth({ fresh = false } = {}) {
  if (fresh) {
    await saveAuth(null);   // rifiutato: se adesso non si rientra, non deve sembrare ancora buono
  } else {
    if (!auth) auth = (await chrome.storage.session.get('twAuth')).twAuth || null;
    if (auth?.token) return auth;
  }
  const mine = await loginWithSaved();
  if (mine) return mine;
  const page = await sendToTab({ type: 'tw:session' });
  if (page?.loggedIn) return { token: null, email: page.email, venueId: page.venueId, userName: page.userName };
  throw new TreatwellError('Serve il login al gestionale: inserisci email e password nel plugin', 'NOT_LOGGED_IN');
}

export async function forgetAuth() {
  await saveAuth(null);
  loginPausedUntil = 0;
}

/** Il canale in tempo reale rifiuta il login: se non è di adesso è scaduto, e la prossima volta se ne fa uno nuovo. */
export async function dropOldAuth() {
  if (auth?.token && Date.now() - (auth.at || 0) > FRESH_LOGIN_MS) await saveAuth(null);
}

export function loginProblem() {
  return Date.now() < loginPausedUntil ? lastLoginError : '';
}

// ---- chiamate ---------------------------------------------------------------

let queue = Promise.resolve();
let lastAt = 0;

/** Una chiamata chiesta dal portale; ritorna {status, data} o {error, code}. Una alla volta. */
export function twCall(method, path, query, body) {
  const once = async (a) => {
    const wait = lastAt + MIN_GAP_MS - Date.now();
    if (wait > 0) await sleep(wait);
    lastAt = Date.now();
    return sendToTab({ type: 'tw:call', method, path, query, body, auth: a?.token ? a : null });
  };
  const run = async () => {
    let a = await getAuth();
    let res = await once(a);
    if (res?.logout) {
      // La sessione della pagina la può rifare solo la reception; la nostra si rifà, e si ritenta.
      if (!a.token) return { error: 'Sessione del gestionale scaduta', code: 'NOT_LOGGED_IN' };
      a = await getAuth({ fresh: true });
      res = await once(a);
    }
    return res || { error: 'Nessuna risposta dalla scheda del gestionale', code: 'NO_RESPONSE' };
  };
  // Una risposta c'è sempre, anche se la scheda si chiude a metà: il portale l'aspettava per 45 secondi.
  queue = queue.then(run).catch((e) => ({ error: e.message, code: e.code || 'NO_RESPONSE' }));
  return queue;
}
