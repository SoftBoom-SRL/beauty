// Il WebSocket con il portale YouRang (wss://…/ws/treatwell). Resta aperto: il
// portale ci spinge le operazioni appena nascono, noi gli mandiamo le modifiche
// di Treatwell appena arrivano. Un ping ogni 20 s tiene sveglio il service
// worker (Chrome 116+) e fa accorgere subito di una connessione caduta.

const PING_MS = 20000;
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
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === 'welcome') {
        backoff = 1000;
        setState('connected', '');
        clearInterval(pingTimer);
        pingTimer = setInterval(() => send({ type: 'ping' }), PING_MS);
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

  function send(msg) {
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
      return true;
    }
    return false;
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
