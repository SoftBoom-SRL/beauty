// Il WebSocket con il portale YouRang (wss://…/ws/treatwell). Resta aperto: il
// portale ci spinge le operazioni appena nascono, noi gli mandiamo le modifiche
// di Treatwell appena arrivano. Un ping ogni 20 s tiene sveglio il service
// worker (Chrome 116+) e fa accorgere subito di una connessione caduta: il
// portale risponde sempre, e se tace per un minuto la si rifà. Riavviato il
// router, la connessione può restare «aperta» per un quarto d'ora.

const PING_MS = 20000;
const SILENCE_MS = 60000;
const MAX_BACKOFF_MS = 60000;

export function wsUrl(portalUrl) {
  const u = new URL(portalUrl.trim());
  u.protocol = u.protocol === 'http:' ? 'ws:' : 'wss:';
  u.pathname = '/ws/treatwell';
  u.search = '';
  return u.toString();
}

export function createPortal({ getHello, onMessage, onState }) {
  let ws = null;
  let heardAt = 0;
  let state = 'off';
  let lastError = '';
  let pingTimer = null;
  let retryTimer = null;
  let backoff = 1000;
  let wanted = false;
  let url = '';

  const setState = (s, err) => {
    state = s;
    if (err !== undefined) lastError = err;
    onState?.(state, lastError);
  };

  function cleanup() {
    clearInterval(pingTimer);
    clearTimeout(retryTimer);
  }

  function scheduleRetry() {
    clearTimeout(retryTimer);
    if (!wanted) return;
    retryTimer = setTimeout(open, backoff);
    backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
  }

  async function open() {
    if (!wanted || (ws && ws.readyState <= WebSocket.OPEN)) return;
    let sock;
    try {
      sock = new WebSocket(url);
    } catch (e) {
      setState('error', `Indirizzo del portale non valido: ${e.message}`);
      return;
    }
    ws = sock;
    setState('connecting');
    sock.onopen = async () => sock.send(JSON.stringify(await getHello()));
    sock.onmessage = (ev) => {
      if (ws !== sock) return;   // l'ultima parola di una connessione già sostituita
      heardAt = Date.now();
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === 'welcome') {
        backoff = 1000;
        setState('connected', '');
        clearInterval(pingTimer);
        pingTimer = setInterval(() => {
          if (Date.now() - heardAt < SILENCE_MS) send({ type: 'ping' });
          else sock.close();
        }, PING_MS);
      } else if (msg.type === 'error') {
        lastError = msg.message || msg.code;
        if (msg.code === 'bad_key') wanted = false;
      }
      onMessage?.(msg);
    };
    sock.onerror = () => { if (!lastError) lastError = 'Portale non raggiungibile'; };
    sock.onclose = (ev) => {
      if (ws !== sock) return;
      ws = null;
      clearInterval(pingTimer);
      setState(wanted ? 'disconnected' : 'off', ev.reason || lastError || 'Connessione chiusa');
      scheduleRetry();
    };
  }

  /** false se il portale non c'è, o non ci ha ancora risposto: quello che arriva prima del saluto fa chiudere la connessione. */
  function send(msg) {
    if (state !== 'connected' || ws?.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(msg));
    return true;
  }

  return {
    start(portalUrl, explicitWsUrl = '') {
      url = explicitWsUrl || wsUrl(portalUrl);
      wanted = true;
      backoff = 1000;
      open();
    },
    stop() {
      wanted = false;
      cleanup();
      if (ws) { const old = ws; ws = null; old.close(1000, 'stop'); }
      setState('off');
    },
    ensure() { if (wanted && !ws) open(); },
    send,
    get state() { return state; },
    get lastError() { return lastError; },
  };
}
