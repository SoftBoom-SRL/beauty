// Treatwell dal service worker: scheda, login e chiamate. Le chiamate le esegue
// lo script nella scheda di pro.treatwell.it, con l'origine della pagina; qui si
// decide solo con quale login (quello del plugin, rifatto da solo se cade, o in
// mancanza quello della pagina) e si ritenta una volta dopo un nuovo login.

import { getSettings } from './settings.js';
import { unseal } from './secret.js';
import { currentConfig } from './config.js';

const TW_ORIGIN = 'https://pro.treatwell.it';
const MIN_GAP_MS = 150;
const LOGIN_PAUSE_MS = 10 * 60 * 1000;

export class TreatwellError extends Error {
  constructor(message, code = 'ERROR') {
    super(message);
    this.code = code;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function findTab() {
  const tabs = await chrome.tabs.query({ url: `${TW_ORIGIN}/*` });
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

/** La scheda di Treatwell: se manca la apre fissata e in secondo piano, e non la lascia sospendere. */
export async function ensureTab({ create = true } = {}) {
  let tab = await findTab();
  if (!tab && create) {
    tab = await chrome.tabs.create({ url: `${TW_ORIGIN}/agenda`, pinned: true, active: false });
    await waitComplete(tab.id);
  }
  if (!tab) throw new TreatwellError('Nessuna scheda del gestionale aperta', 'NO_TAB');
  if (tab.discarded) {
    await chrome.tabs.reload(tab.id);
    await waitComplete(tab.id);
  }
  if (tab.autoDiscardable) chrome.tabs.update(tab.id, { autoDiscardable: false }).catch(() => {});
  return tab.id;
}

export async function sendToTab(msg, { create = true } = {}) {
  const tabId = await ensureTab({ create });
  const full = { ...msg, cfg: msg.cfg || (await currentConfig()) };
  try {
    return await chrome.tabs.sendMessage(tabId, full);
  } catch {
    // Scheda aperta prima dell'installazione o di un aggiornamento del plugin.
    await chrome.scripting.executeScript({ target: { tabId }, files: ['vendor/paho-mqtt.js', 'lib/rules.js', 'content.js'] });
    return chrome.tabs.sendMessage(tabId, full);
  }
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
    lastLoginError = res?.error || 'Accesso al gestionale non riuscito';
    throw new TreatwellError(lastLoginError, res?.status === 401 || res?.status === 422 ? 'BAD_CREDENTIALS' : 'LOGIN_FAILED');
  }
  lastLoginError = '';
  loginPausedUntil = 0;
  const value = { token: res.token, email: res.email, venueId: res.venueId, userName: res.userName };
  await saveAuth(value);
  return value;
}

async function loginWithSaved() {
  const { twEmail, twPasswordSealed } = await getSettings();
  if (!twEmail || !twPasswordSealed) return null;
  if (Date.now() < loginPausedUntil) throw new TreatwellError(lastLoginError || 'Credenziali del gestionale da controllare', 'BAD_CREDENTIALS');
  try {
    return await login(twEmail, await unseal(twPasswordSealed));
  } catch (e) {
    // Dopo un rifiuto non si riprova a raffica: le credenziali sono sbagliate.
    if (e.code === 'BAD_CREDENTIALS') loginPausedUntil = Date.now() + LOGIN_PAUSE_MS;
    throw e;
  }
}

/** Il login da usare: quello del plugin (rifatto se serve), altrimenti la sessione della pagina. */
export async function getAuth({ fresh = false } = {}) {
  if (!fresh) {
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
    const cfg = await currentConfig();
    let a;
    try {
      a = await getAuth();
    } catch (e) {
      return { error: e.message, code: e.code };
    }
    let res = await once(a);
    // Un 401 è un logout (salvo «too long» di synch.json): nuovo login e un altro tentativo.
    const text = JSON.stringify(res?.data ?? '').toLowerCase();
    const notLogout = cfg.not_logout_text && text.includes(String(cfg.not_logout_text).toLowerCase());
    if (res?.status === 401 && a?.token && !notLogout) {
      try {
        a = await getAuth({ fresh: true });
        res = await once(a);
      } catch (e) {
        return { error: e.message, code: e.code };
      }
    }
    return res || { error: 'Nessuna risposta dalla scheda del gestionale', code: 'NO_RESPONSE' };
  };
  const p = queue.then(run, run);
  queue = p.catch(() => {});
  return p;
}
