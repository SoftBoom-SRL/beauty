// Gira dentro pro.treatwell.it ed esegue, con l'origine della pagina, quello che
// il plugin gli chiede: leggere la sessione aperta, fare login, eseguire una
// chiamata API, ascoltare il canale in tempo reale (Paho MQTT, come il
// gestionale). Non sa niente di prenotazioni: cosa chiamare lo decide il
// portale. Come chiamare (percorsi, nomi, chiavi) arriva dalla configurazione
// che il portale manda al plugin: se Treatwell cambia, si aggiorna il portale.
// vendor/paho-mqtt.js e lib/rules.js sono caricati prima di questo file.

(() => {
  if (globalThis.__yourangTreatwell3) return;
  globalThis.__yourangTreatwell3 = true;

  const { allowed, pick, fill, isLogout } = globalThis.TWRules;
  let pageCfg = null; // valori letti da config.js del gestionale

  async function pageConfig(cfg) {
    if (pageCfg) return pageCfg;
    const text = await (await fetch(cfg.api.config_js, { cache: 'no-cache' })).text();
    const read = (name) => (name ? text.match(new RegExp(`${name}\\s*:\\s*['"]([^'"]*)['"]`))?.[1] : undefined);
    const key = read(cfg.api.key_var);
    if (!key) throw new Error('Chiave dell\'app del gestionale non trovata nella pagina');
    const endpoint = (read(cfg.api.endpoint_var) || cfg.api.endpoint_default).replace(/\/$/, '');
    if (!/^https:\/\//.test(endpoint)) throw new Error('Indirizzo delle API del gestionale non valido');
    pageCfg = {
      key,
      endpoint,
      mqttHost: read(cfg.mqtt.host_var) || cfg.mqtt.host_default,
      mqttPort: Number(read(cfg.mqtt.port_var) || cfg.mqtt.port_default),
      mqttSsl: (read(cfg.mqtt.ssl_var) || '1') !== '0',
    };
    return pageCfg;
  }

  async function readPersisted(s) {
    if (indexedDB.databases) {
      const dbs = await indexedDB.databases();
      if (!dbs.some((d) => d.name === s.idb)) return null;
    }
    return new Promise((resolve, reject) => {
      const open = indexedDB.open(s.idb);
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        if (!db.objectStoreNames.contains(s.store)) { db.close(); resolve(null); return; }
        const store = db.transaction(s.store, 'readonly').objectStore(s.store);
        const keys = store.getAllKeys();
        keys.onerror = () => reject(keys.error);
        keys.onsuccess = () => {
          const key = keys.result.find((k) => String(k).startsWith(s.key_prefix));
          if (!key) { db.close(); resolve(null); return; }
          const get = store.get(key);
          get.onerror = () => reject(get.error);
          get.onsuccess = () => { db.close(); resolve(get.result); };
        };
      };
    });
  }

  // La sessione aperta dalla reception nel gestionale, se c'è.
  async function pageSession(cfg) {
    let state = await readPersisted(cfg.session);
    if (!state) return null;
    if (typeof state === 'string') state = JSON.parse(state);
    let root = state[cfg.session.root];
    if (typeof root === 'string') root = JSON.parse(root);
    const token = pick(root, cfg.session.token);
    if (!token) return null;
    return { token, email: pick(root, cfg.session.email), venueId: Number(pick(root, cfg.session.venue)), userName: pick(root, cfg.session.name) };
  }

  async function resolveAuth(cfg, auth) {
    return auth?.token ? auth : pageSession(cfg);
  }

  function headers(cfg, page, token, json) {
    const h = { [cfg.api.client_header]: page.key, 'Accept-Language': cfg.api.language, Accept: 'application/json' };
    if (token) h[cfg.api.auth_header] = fill(cfg.api.auth_format, { token });
    if (json) h['Content-Type'] = 'application/json';
    return h;
  }

  async function parse(res) {
    const text = await res.text();
    try { return { status: res.status, data: text ? JSON.parse(text) : null }; }
    catch { return { status: res.status, data: text.slice(0, 500) }; }
  }

  async function login({ cfg, email, password }) {
    const page = await pageConfig(cfg);
    const res = await fetch(page.endpoint + cfg.login.path, {
      method: cfg.login.method, headers: headers(cfg, page, null, true), body: JSON.stringify(fill(cfg.login.body, { email, password })),
    });
    const out = await parse(res);
    const token = pick(out.data, cfg.login.token);
    if (res.ok && token) {
      return { ok: true, token, email: pick(out.data, cfg.login.email) || email, venueId: Number(pick(out.data, cfg.login.venue)), userName: pick(out.data, cfg.login.name) };
    }
    const info = out.data && (out.data.info || out.data.errors);
    return { ok: false, status: res.status, error: info ? String(info) : 'Accesso al gestionale non riuscito' };
  }

  async function session({ cfg, auth }) {
    const a = await resolveAuth(cfg, auth);
    return a ? { loggedIn: true, venueId: a.venueId, email: a.email, userName: a.userName } : { loggedIn: false };
  }

  async function call({ cfg, auth, method, path, query, body }) {
    const a = await resolveAuth(cfg, auth);
    if (!a) return { error: 'Sessione del gestionale non attiva', code: 'NOT_LOGGED_IN' };
    if (!allowed(method, path, a.venueId, cfg.calls)) return { error: `Chiamata non consentita: ${method} ${path}`, code: 'NOT_ALLOWED' };
    const page = await pageConfig(cfg);
    const url = new URL(page.endpoint + path);
    for (const [k, v] of Object.entries(query || {})) if (v != null) url.searchParams.set(k, String(v));
    const res = await fetch(url, { method, headers: headers(cfg, page, a.token, body != null), body: body == null ? undefined : JSON.stringify(body) });
    const out = await parse(res);
    if (isLogout(out.status, out.data, cfg.not_logout_text)) {
      pageCfg = null;
      out.logout = true;
    }
    return out;
  }

  // ---- canale in tempo reale ------------------------------------------------

  let mqtt = null;             // il canale acceso adesso, anche mentre si collega; null se è spento
  let reconnectTimer = null;
  let watchdog = null;
  let backoff = 2000;

  function tell(msg) {
    try { chrome.runtime.sendMessage(msg).catch(() => {}); } catch { stopMqtt(); /* plugin aggiornato: ascolta la copia nuova */ }
  }

  function stopMqtt() {
    clearTimeout(reconnectTimer);
    clearInterval(watchdog);
    const client = mqtt?.client;
    mqtt = null;   // prima di chiudere: Paho chiama subito onConnectionLost, e il canale spento si riaccendeva da solo
    if (client) { try { client.disconnect(); } catch { /* già chiuso */ } }
  }

  async function startMqtt({ cfg, auth }) {
    stopMqtt();
    const current = { client: null, lastMessageAt: Date.now() };
    mqtt = current;
    const a = await resolveAuth(cfg, auth);
    if (!a) return { ok: false, error: 'Sessione del gestionale non attiva', code: 'NOT_LOGGED_IN' };
    const page = await pageConfig(cfg);
    const m = cfg.mqtt;
    const topics = m.topics.map((t) => fill(t, { venue: a.venueId }));
    const clientId = fill(m.client_id, { email: a.email, ts: Date.now(), rand: Math.round(1e5 * Math.random()) });
    const client = new Paho.Client(page.mqttHost, page.mqttPort, m.path, clientId);
    current.client = client;
    client.onMessageArrived = (msg) => {
      current.lastMessageAt = Date.now();
      if (topics.includes(msg.destinationName)) tell({ type: 'tw:realtime', payload: msg.payloadString });
    };
    client.onConnectionLost = (e) => {
      if (mqtt !== current) return;
      tell({ type: 'tw:mqtt:down', reason: e?.errorMessage || '' });
      scheduleReconnect({ cfg, auth });
    };
    return new Promise((resolve) => {
      client.connect({
        useSSL: page.mqttSsl, userName: a.email, password: a.token, timeout: 15, keepAliveInterval: 30,
        onSuccess: () => {
          if (mqtt !== current) {   // nel frattempo l'hanno spento, o ne è partito un altro
            client.disconnect();
            resolve({ ok: true });
            return;
          }
          backoff = 2000;
          for (const t of topics) client.subscribe(t, { qos: 0 });
          if (m.ping_topic) client.subscribe(m.ping_topic, { qos: 0 });
          clearInterval(watchdog);
          watchdog = setInterval(() => {
            if (mqtt === current && Date.now() - current.lastMessageAt > m.silence_ms) {
              tell({ type: 'tw:mqtt:down', reason: 'silenzio' });
              scheduleReconnect({ cfg, auth }, 0);
            }
          }, 20000);
          tell({ type: 'tw:mqtt:up' });
          resolve({ ok: true });
        },
        onFailure: (e) => {
          if (mqtt !== current) { resolve({ ok: true }); return; }
          const expired = /code:4|code:5|Bad Connack/i.test(e?.errorMessage || '');
          tell({ type: 'tw:mqtt:down', reason: e?.errorMessage || '', auth_expired: expired });
          if (!expired) scheduleReconnect({ cfg, auth });
          resolve({ ok: false, error: e?.errorMessage || 'Canale in tempo reale non raggiungibile', code: expired ? 'NOT_LOGGED_IN' : 'MQTT_DOWN' });
        },
      });
    });
  }

  function scheduleReconnect(args, delay = backoff) {
    clearTimeout(reconnectTimer);
    // Se non riesce nemmeno a partire ci pensa il plugin, al prossimo controllo.
    reconnectTimer = setTimeout(() => startMqtt(args).catch(() => {}), delay);
    backoff = Math.min(backoff * 2, 60000);
  }

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (sender.id !== chrome.runtime.id || !msg?.cfg) return false;
    let job = null;
    if (msg.type === 'tw:session') job = session(msg);
    else if (msg.type === 'tw:login') job = login(msg);
    else if (msg.type === 'tw:call') job = call(msg);
    else if (msg.type === 'tw:mqtt:start') job = startMqtt(msg);
    else if (msg.type === 'tw:mqtt:stop') job = Promise.resolve(stopMqtt() || { ok: true });
    else if (msg.type === 'tw:mqtt:status') job = Promise.resolve({ connected: !!mqtt?.client?.isConnected?.() });
    if (!job) return false;
    job.then(sendResponse, (e) => {
      const text = String(e?.message || e);
      // Così `fetch` dice che la rete o il server non rispondono: lo legge la reception.
      sendResponse({ error: e instanceof TypeError ? `Il gestionale non risponde (${text})` : text, code: 'CONTENT_ERROR' });
    });
    return true;
  });
})();
