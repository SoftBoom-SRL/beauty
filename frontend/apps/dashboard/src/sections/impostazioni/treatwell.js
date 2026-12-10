// treatwell.js — logica pura del pannello «Collegamento Treatwell» (nessun
// React): in che stato è il collegamento, cosa dire al titolare, quali
// abbinamenti sono cambiati, e il passaggio del codice al plugin di Chrome.

/* L'id del plugin è fisso (chiave nel manifest del plugin): la dashboard aperta
 * nello stesso Chrome gli passa il codice di collegamento con un clic. */
export const TREATWELL_EXTENSION_ID = 'gpbpahfphnpbiedkclaeojfeckdfbepm';

/** 'loading' | 'unpaired' | 'offline' | 'no_login' | 'ok' */
export function linkState(status) {
  if (!status) return 'loading';
  if (!status.paired) return 'unpaired';
  if (!status.online) return 'offline';
  if (!status.treatwell_logged_in) return 'no_login';
  return 'ok';
}

/** Titolo, spiegazione e tono del riquadro di stato. `fmt` formatta un istante. */
export function stateText(status, t, fmt = (x) => String(x)) {
  const state = linkState(status);
  if (state === 'loading') return { tone: 'muted', title: t('Caricamento…', 'Loading…'), sub: '' };
  if (state === 'unpaired') return {
    tone: 'muted',
    title: t('Non collegato', 'Not connected'),
    sub: t('Installa il plugin «YouRang per Treatwell» nel Chrome del computer della reception, poi collegalo da qui.',
      'Install the “YouRang for Treatwell” plugin in the Chrome of the front-desk computer, then connect it from here.'),
  };
  if (state === 'offline') return {
    tone: 'danger',
    title: t('Plugin spento', 'Plugin offline'),
    sub: (status.last_seen_at ? t('Ultimo contatto ', 'Last seen ') + fmt(status.last_seen_at) + '. ' : '')
      + t('Il computer della reception o Chrome sono spenti: le prenotazioni restano in coda e partono appena si riaccende.',
        'The front-desk computer or Chrome is off: bookings stay queued and go out as soon as it is back on.'),
  };
  if (state === 'no_login') return {
    tone: 'warn',
    title: t('Serve il login a Treatwell', 'Treatwell login needed'),
    sub: t('Il plugin è acceso ma non entra in Treatwell: inserisci email e password di Treatwell nel plugin.',
      'The plugin is on but cannot sign in to Treatwell: enter the Treatwell email and password in the plugin.'),
  };
  return {
    tone: 'ok',
    title: t('Collegato e in tempo reale', 'Connected, real time'),
    sub: (status.treatwell_user ? status.treatwell_user + ' · ' : '')
      + (status.last_change_at ? t('ultima modifica da Treatwell ', 'last change from Treatwell ') + fmt(status.last_change_at) : t('in ascolto delle modifiche', 'listening for changes')),
  };
}

export const TONE_COLOR = { ok: 'var(--ok)', warn: 'var(--warn)', danger: 'var(--danger)', muted: 'var(--muted-2)' };

/** Le righe dell'abbinamento che il titolare ha cambiato (quelle da salvare). */
export function mappingChanges(original, draft) {
  const diff = (rows, key) => {
    const before = new Map((original?.[rows] || []).map((r) => [r.treatwell_id, r[key] ?? null]));
    return (draft?.[rows] || [])
      .filter((r) => (before.get(r.treatwell_id) ?? null) !== (r[key] ?? null))
      .map((r) => ({ treatwell_id: r.treatwell_id, [key]: r[key] ?? null }));
  };
  return { staff: diff('staff', 'operator_id'), services: diff('services', 'service_id') };
}

/** Quante righe di Treatwell non sono ancora abbinate. */
export function unmappedCount(mapping) {
  return (mapping?.staff || []).filter((r) => r.operator_id == null).length
    + (mapping?.services || []).filter((r) => r.service_id == null).length;
}

export function opLabel(op, t) {
  const kind = { book: t('Prenota', 'Book'), move: t('Sposta', 'Move'), cancel: t('Disdici', 'Cancel') }[op.kind] || op.kind;
  const status = {
    pending: t('in coda', 'queued'), sent: t('in corso', 'in progress'), done: t('fatto', 'done'),
    failed: t('non riuscito', 'failed'), blocked: t('fermo', 'on hold'),
  }[op.status] || op.status;
  return { kind, status, bad: op.status === 'failed' || op.status === 'blocked' || !!op.conflict };
}

/** Passa il codice al plugin installato in questo Chrome. true se l'ha accettato. */
export function sendCodeToPlugin(code, apiUrl, chromeObj = globalThis.chrome, timeoutMs = 4000) {
  const send = chromeObj?.runtime?.sendMessage;
  if (typeof send !== 'function') return Promise.resolve(false);
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), timeoutMs);
    try {
      send.call(chromeObj.runtime, TREATWELL_EXTENSION_ID, { type: 'pair', code, api: apiUrl }, (res) => {
        clearTimeout(timer);
        // Senza plugin Chrome chiama la risposta con lastError: non è un errore per noi.
        void chromeObj.runtime.lastError;
        resolve(!!res?.ok);
      });
    } catch {
      clearTimeout(timer);
      resolve(false);
    }
  });
}
