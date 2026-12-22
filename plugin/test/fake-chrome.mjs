// Un Chrome finto quanto basta a far girare il plugin vero: schede, messaggi, memoria, sveglie.
//
// Ogni scheda del gestionale esegue gli script veri (Paho compreso) con una sessione, un
// server e un canale in tempo reale finti; il portale è un WebSocket finto che risponde come
// `backend/apps/treatwell/consumers.py`. Il tempo lo fanno passare le prove:
// `await world.wait(30)` sono trenta secondi, anche per il plugin.

import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import vm from 'node:vm';

export const VENUE = 27405;
export const OTHER_VENUE = 11111;
export const RECEPTION = 'reception@salone.it';
export const OTHER_SALON = 'reception@altro-salone.it';
export const SAVED_LOGIN = { twEmail: RECEPTION, twPasswordSealed: 'sigillata:giusta' };

const PLUGIN = fileURLToPath(new URL('..', import.meta.url));
const PAGE_URL = 'https://pro.treatwell.it/agenda';
const MANIFEST = JSON.parse(readFileSync(join(PLUGIN, 'manifest.json'), 'utf8'));
const PAGE_SCRIPTS = MANIFEST.content_scripts[0].js;
const compiled = new Map(PAGE_SCRIPTS.map((name) => [name, new vm.Script(readFileSync(join(PLUGIN, name), 'utf8'), { filename: name })]));

// Le parole con cui Chrome dice perché una scheda non ha risposto: il plugin ci si regola.
const NOBODY_THERE = 'Could not establish connection. Receiving end does not exist.';
const CLOSED_HALFWAY = 'A listener indicated an asynchronous response by returning true, but the message channel closed before a response was received';
const ERROR_PAGE = 'Frame with ID 0 is showing error page';

const copy = (x) => (x === undefined ? undefined : JSON.parse(JSON.stringify(x)));

function event() {
  const listeners = new Set();
  return {
    addListener: (f) => listeners.add(f),
    removeListener: (f) => listeners.delete(f),
    fire: (...args) => [...listeners].forEach((f) => f(...args)),
  };
}

// ---- il gestionale -------------------------------------------------------------

/** Chi può entrare, chi è entrato, che cosa gli è stato chiesto. */
class Software {
  users = { [RECEPTION]: { password: 'giusta', venue: VENUE }, [OTHER_SALON]: { password: 'giusta', venue: OTHER_VENUE } };
  tokens = new Map();
  session = null;        // quella che la pagina crede aperta
  requests = [];         // «METODO percorso», nell'ordine
  channels = new Set();  // i canali in tempo reale collegati adesso
  opened = 0;            // quanti se ne sono aperti in tutto
  online = true;
  channelOnline = true;  // il server del canale risponde
  seconds = 0.1;         // quanto ci mette a rispondere il resto

  enter(email) {
    const token = `${email}/${this.tokens.size + 1}`;
    this.tokens.set(token, email);
    return token;
  }

  /** La reception entra dalla pagina. */
  signIn(email = RECEPTION) { this.session = { token: this.enter(email), email }; }

  signOut() { this.session = null; }

  /** Le sessioni aperte fin qui scadono, e chi le usa non lo sa. */
  expire() { this.tokens.forEach((email, token) => this.tokens.set(token, null)); }

  count(what) { return this.requests.filter((x) => x.startsWith(what)).length; }

  answer(method, path, headers, body) {
    if (path === '/config.js') return [200, "window.config = { UALA_API_KEY: 'chiave', UALA_API_ENDPOINT: 'https://api.gestionale/v1' }"];
    path = path.replace('/v1', '');
    this.requests.push(`${method} ${path}`);
    if (path === '/sessions.json') {
      const { email, password } = body.user;
      if (this.users[email]?.password !== password) return [401, { info: 'Email o password errate.' }];
      return [200, { data: { auth_token: this.enter(email), email, venue_id: this.users[email].venue, full_name: 'Reception' } }];
    }
    if (!this.tokens.get(headers.Authorization?.replace('Token ', ''))) return [401, { errors: 'unauthorized' }];
    return [200, { path }];
  }

  /** Una novità sul canale in tempo reale. */
  publish(text, topic = `/api/venues/${VENUE}/sync`) {
    for (const channel of this.channels) if (channel.topics.has(topic)) channel.publish(topic, text);
  }
}

/** La `fetch` di una pagina. Quello che si chiede succede anche se la pagina poi non aspetta la risposta. */
const fetchFrom = (software, page) => async (url, { method = 'GET', headers = {}, body } = {}) => {
  if (!software.online) throw new TypeError('Failed to fetch');
  const [status, data] = software.answer(method, new URL(url, PAGE_URL).pathname, headers, body && JSON.parse(body));
  await new Promise((done) => { page.after(software.seconds, done); });
  return { status, ok: status < 400, text: async () => (typeof data === 'string' ? data : JSON.stringify(data)) };
};

/** L'archivio dove la pagina del gestionale tiene la sessione, come lo legge content.js. */
function indexedDBOf(software) {
  const request = (result) => {
    const req = { result };
    queueMicrotask(() => req.onsuccess());
    return req;
  };
  const sessions = () => {
    const { token, email } = software.session || {};
    return token ? { currentUser: { auth_token: token, email, full_name: 'Reception' }, currentVenueId: software.users[email].venue } : {};
  };
  const store = {
    getAllKeys: () => request(['persist:uala']),
    get: () => request(JSON.stringify({ sessions: JSON.stringify(sessions()) })),
  };
  const db = { objectStoreNames: { contains: () => true }, transaction: () => ({ objectStore: () => store }), close() {} };
  return { databases: async () => [{ name: 'localforage' }], open: () => request(db) };
}

/** Il server del canale in tempo reale, visto da una pagina: quanto serve di MQTT. */
const channelFor = (software, page) => class {
  page = page;
  topics = new Set();
  readyState = 0;

  constructor() {
    software.opened += 1;
    if (software.channelOnline) page.after(0.05, () => {
      if (!software.online) { this.onerror({}); return; }
      this.readyState = 1;
      this.onopen();
    });
  }

  send(buffer) {
    const bytes = new Uint8Array(buffer);
    const type = bytes[0] >> 4;
    let at = 1;
    while (bytes[at] & 0x80) at += 1;   // la lunghezza, che qui non serve
    at += 1;
    const text = () => {
      const size = bytes[at] * 256 + bytes[at + 1];
      at += 2 + size;
      return Buffer.from(bytes.slice(at - size, at)).toString();
    };
    if (type === 1) {          // CONNECT: protocollo, versione, id, utente, password
      text();
      at += 4;
      text();
      text();
      const welcome = !!software.tokens.get(text());
      if (welcome) software.channels.add(this);
      this.reply([0x20, 2, 0, welcome ? 0 : 5]);
    } else if (type === 8) {   // SUBSCRIBE: numero, argomento
      const id = bytes.slice(at, at + 2);
      at += 2;
      this.topics.add(text());
      this.reply([0x90, 3, ...id, 0]);
    } else if (type === 12) {  // PINGREQ
      this.reply([0xd0, 0]);
    }
  }

  reply(bytes) {
    page.after(0.02, () => { if (this.readyState === 1) this.onmessage?.({ data: Uint8Array.from(bytes).buffer }); });
  }

  publish(topic, text) {
    const body = [0, topic.length, ...Buffer.from(topic), ...Buffer.from(text)];
    this.reply([0x30, (body.length % 128) | 0x80, body.length >> 7, ...body]);
  }

  close() {
    this.readyState = 3;
    software.channels.delete(this);
  }

  /** Cade, e la pagina se ne accorge. */
  drop() {
    this.close();
    this.onclose({});
  }
};

// ---- le schede --------------------------------------------------------------------

/** Una pagina del gestionale caricata in una scheda, con dentro gli script del plugin. */
class Page {
  alive = true;
  frozen = false;
  listeners = [];
  waiting = new Set();

  constructor(world, tab) {
    this.software = world.software;
    this.context = vm.createContext({
      chrome: {
        runtime: {
          id: 'plugin',
          onMessage: { addListener: (f) => this.listeners.push(f) },
          sendMessage: (msg) => {
            if (tab.page !== this) throw new Error('Extension context invalidated.');
            world.events.onMessage.fire(copy(msg), { id: 'plugin', tab: describe(tab) }, () => {});
            return Promise.resolve();
          },
        },
      },
      setTimeout: (f, ms) => setTimeout(() => this.run(f), ms),
      setInterval: (f, ms) => setInterval(() => this.run(f), ms),
      fetch: fetchFrom(world.software, this),
      indexedDB: indexedDBOf(world.software),
      WebSocket: channelFor(world.software, this),
      clearTimeout, clearInterval, Date, URL, TypeError, console,
    });
    this.context.self = this.context;
  }

  load(files) { for (const name of files) compiled.get(name).runInContext(this.context); }

  run(f) { if (this.alive && !this.frozen) f(); }

  after(seconds, f) { setTimeout(() => this.run(f), seconds * 1000); }

  receive(msg) {
    return new Promise((resolve, reject) => {
      if (!this.listeners.length) { reject(new Error(NOBODY_THERE)); return; }
      this.waiting.add(reject);
      const answer = (res) => { this.waiting.delete(reject); resolve(copy(res)); };
      this.run(() => this.listeners.forEach((listen) => listen(copy(msg), { id: 'plugin' }, answer)));
    });
  }

  /** Ricaricata o chiusa: il canale muore senza dirlo, e chi aspettava una risposta non l'avrà. */
  die() {
    this.alive = false;
    for (const channel of this.software.channels) if (channel.page === this) this.software.channels.delete(channel);
    for (const reject of this.waiting) reject(new Error(CLOSED_HALFWAY));
  }
}

const describe = ({ id, url, status, pinned, active, discarded }) => ({ id, url, status, pinned, active, discarded, autoDiscardable: true });

// ---- il portale ----------------------------------------------------------------------

/** Il WebSocket del portale: vuole prima il saluto, controlla il salone, fa eseguire le chiamate. */
class Portal {
  venue = VENUE;
  sockets = [];
  received = [];
  calls = [];
  answersPing = true;

  get socket() { return this.sockets.at(-1); }

  /** Che cosa ha detto il plugin del login, ogni volta. */
  get logins() { return this.received.filter((m) => m.treatwell).map((m) => m.treatwell.logged_in); }

  get loggedIn() { return this.logins.at(-1); }

  /** Le novità del gestionale arrivate fin qui. */
  get news() { return this.received.filter((m) => m.type === 'realtime').map((m) => m.payload); }

  receive(socket, msg) {
    this.received.push(msg);
    if (!socket.greeted && msg.type !== 'hello') { socket.drop(4001); return; }
    if (msg.type === 'hello') {
      socket.greeted = true;
      socket.say({ type: 'welcome', salon: { id: 1, name: 'Salone' } });
    }
    if (msg.treatwell?.logged_in && msg.treatwell.venue_id !== this.venue) {
      socket.say({ type: 'error', code: 'wrong_venue', message: 'Questo login è di un altro salone' });
    }
    if (msg.type === 'ping' && this.answersPing) socket.say({ type: 'pong' });
    if (msg.type === 'call_result') Object.assign(this.calls[msg.id - 1], msg);
  }

  /** Fa eseguire una chiamata al plugin: la risposta, quando arriva, compare in ciò che ritorna. */
  call(method, path, body = null) {
    const id = this.calls.push({});
    this.socket.say({ type: 'call', id, method, path: `/venues/${VENUE}${path}`, query: null, body });
    return this.calls[id - 1];
  }
}

const portalSocket = (portal) => class {
  static OPEN = 1;
  readyState = 0;
  greeted = false;

  constructor() {
    portal.sockets.push(this);
    setTimeout(() => {
      this.readyState = 1;
      this.onopen();
    }, 20);
  }

  send(text) { if (this.readyState === 1) portal.receive(this, JSON.parse(text)); }

  say(msg) { setTimeout(() => { if (this.readyState === 1) this.onmessage({ data: JSON.stringify(msg) }); }, 10); }

  close() { this.drop(1000); }

  drop(code = 1006) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    setTimeout(() => this.onclose({ code, reason: '' }), 10);
  }
};

// ---- tutto insieme ---------------------------------------------------------------------

export class World {
  software = new Software();
  portal = new Portal();
  tabs = [];
  local = {};
  session = {};
  badge = '';
  loading = 0.5;      // quanto ci mette una pagina a caricarsi
  events = Object.fromEntries(['onMessage', 'onMessageExternal', 'onInstalled', 'onStartup', 'onAlarm', 'onUpdated', 'onRemoved'].map((name) => [name, event()]));

  constructor(timers) {
    this.timers = timers;
    // Il gestionale si fa sentire spesso anche quando non c'è niente di nuovo.
    setInterval(() => this.software.publish('', '/api/ping'), 10000);
  }

  /** Fa passare il tempo, un decimo di secondo alla volta. */
  async wait(seconds) {
    for (let i = 0; i < seconds * 10; i++) {
      this.timers.tick(100);
      await new Promise(setImmediate);
    }
  }

  /** Accende il plugin, già collegato al portale; `settings`: che altro ha salvato. */
  async start(t, settings = {}) {
    Object.assign(this.local, { bridgeKey: 'ytw_prova', ...settings });
    Object.assign(globalThis, {
      chrome: this.chrome(),
      WebSocket: portalSocket(this.portal),
      fetch: async () => ({ ok: true, status: 200, json: async () => ({ key: 'ytw_nuova', salon_name: 'Salone' }) }),
    });
    // Una copia per prova: i moduli del plugin tengono lo stato in memoria.
    const dir = mkdtempSync(join(tmpdir(), 'plugin-'));
    t.after(() => rmSync(dir, { recursive: true }));
    cpSync(PLUGIN, dir, { recursive: true });
    writeFileSync(join(dir, 'package.json'), '{"type": "module"}');
    writeFileSync(join(dir, 'lib/secret.js'), `
      export const seal = async (text) => 'sigillata:' + text;
      export async function unseal(sealed) {
        if (!sealed.startsWith('sigillata:')) throw new Error('chiave persa');
        return sealed.slice('sigillata:'.length);
      }
    `);
    await import(pathToFileURL(join(dir, 'background.js')));
  }

  /** Un pulsante del popup. */
  popup(type, data = {}) {
    return new Promise((resolve) => { this.events.onMessage.fire({ type, ...data }, { id: 'plugin' }, resolve); });
  }

  /** Apre una scheda del gestionale; `scripts: false` se era aperta da prima di installare il plugin. */
  open({ scripts = true, ...options } = {}) {
    const tab = { id: this.tabs.length + 1, pinned: false, active: true, discarded: false, ...options, url: '' };
    this.tabs.push(tab);
    this.load(tab, scripts);
    return tab;
  }

  load(tab, scripts = true) {
    const turn = (tab.turn ?? 0) + 1;
    const step = (part, f) => setTimeout(() => { if (tab.turn === turn && !tab.closed) f(); }, this.loading * part * 1000);
    tab.page?.die();
    Object.assign(tab, { turn, page: null, status: 'loading', discarded: false });
    step(0.5, () => { tab.url = PAGE_URL; });   // da qui la si trova cercandola per indirizzo
    step(1, () => {
      tab.page = new Page(this, tab);
      tab.broken = !this.software.online;
      if (scripts && !tab.broken) tab.page.load(PAGE_SCRIPTS);
      tab.status = 'complete';
      this.events.onUpdated.fire(tab.id, { status: 'complete' }, describe(tab));
    });
  }

  /** Il plugin si aggiorna: nella pagina già aperta gli script di prima restano, senza più nessuno che li ascolti. */
  orphan(tab) { tab.page = new Page(this, tab); }

  /** Chrome sospende la scheda per risparmiare memoria. */
  discard(tab) {
    tab.page.die();
    Object.assign(tab, { page: null, status: 'unloaded', discarded: true });
  }

  close(tab) {
    tab.closed = true;
    tab.page?.die();
    this.events.onRemoved.fire(tab.id, {});
  }

  get openTabs() { return this.tabs.filter((tab) => !tab.closed); }

  chrome() {
    const { events } = this;
    const area = (data) => ({
      get: async (keys) => copy(typeof keys === 'string' ? (keys in data ? { [keys]: data[keys] } : {}) : { ...keys, ...Object.fromEntries(Object.keys(keys).filter((k) => k in data).map((k) => [k, data[k]])) }),
      set: async (patch) => { Object.assign(data, copy(patch)); },
      remove: async (key) => { delete data[key]; },
    });
    const find = (id) => {
      const tab = this.openTabs.find((x) => x.id === id);
      if (!tab) throw new Error(`No tab with id: ${id}.`);
      return tab;
    };
    return {
      runtime: {
        id: 'plugin', getManifest: () => MANIFEST, onMessage: events.onMessage, onMessageExternal: events.onMessageExternal,
        onInstalled: events.onInstalled, onStartup: events.onStartup,
      },
      action: { setBadgeText: ({ text }) => { this.badge = text; }, setBadgeBackgroundColor() {} },
      alarms: { create: (name, { periodInMinutes }) => setInterval(() => events.onAlarm.fire({ name }), periodInMinutes * 60000), onAlarm: events.onAlarm },
      power: { requestKeepAwake: () => { this.awake = true; }, releaseKeepAwake: () => { this.awake = false; } },
      storage: { local: area(this.local), session: area(this.session) },
      tabs: {
        onUpdated: events.onUpdated,
        onRemoved: events.onRemoved,
        query: async () => this.openTabs.filter((tab) => tab.url).map(describe),
        get: async (id) => describe(find(id)),
        create: async (options) => describe(this.open(options)),
        update: async (id, patch) => { Object.assign(find(id), patch); },
        reload: async (id) => this.load(find(id)),
        sendMessage: async (id, msg) => {
          const { page } = this.openTabs.find((x) => x.id === id) ?? {};
          if (!page) throw new Error(NOBODY_THERE);
          return page.receive(msg);
        },
      },
      scripting: {
        executeScript: async ({ target, files }) => {
          const tab = find(target.tabId);
          while (!tab.page) await new Promise((done) => { setTimeout(done, 100); });   // aspetta che finisca di caricare
          if (tab.broken) throw new Error(ERROR_PAGE);
          tab.page.load(files);
        },
      },
    };
  }
}

/** Le prove cominciano da qui: la reception è dentro il gestionale e il plugin è appena partito. */
export async function world(t, { signedIn = true, settings, before } = {}) {
  t.mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: new Date('2026-12-22T09:00:00') });
  const w = new World(t.mock.timers);
  if (signedIn) w.software.signIn();
  await before?.(w);
  await w.start(t, settings);
  await w.wait(5);
  return w;
}
