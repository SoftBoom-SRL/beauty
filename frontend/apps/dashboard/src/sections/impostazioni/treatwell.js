// treatwell.js — logica pura del pannello «Collegamento agenda esterna»
// (backend: apps/treatwell). Nessun React: stato del collegamento, cosa dire al
// titolare, passi dell'installazione guidata, versioni del plugin, dialogo con
// il plugin installato in questo Chrome. Agli utenti il gestionale esterno non
// si nomina: è «il gestionale» della reception.

/* L'id del plugin è fisso (chiave nel manifest): la dashboard aperta nello
 * stesso Chrome gli parla direttamente (externally_connectable). */
export const TREATWELL_EXTENSION_ID = 'gpbpahfphnpbiedkclaeojfeckdfbepm';
export const PLUGIN_NAME = 'YouRang Collegamento Agenda';
/* Scritto da tools/plugin_zip.py accanto allo zip, in public/plugin/. */
export const PLUGIN_INFO_URL = '/plugin/version.json';
export const EXTENSIONS_PAGE = 'chrome://extensions';

/** Con più sedi il titolare sceglie quale corrisponde al salone sul gestionale. */
export const hasLocationChoice = (locations) => Array.isArray(locations) && locations.length > 1;

/** Le voci della scelta della sede: «non scelta» (null, come finora) e le sedi.
 *  Con più sedi collegate (`status.connections`) ogni collegamento ha la sua sede:
 *  niente «non scelta», e le sedi degli altri collegamenti non si propongono. */
export function locationOptions(locations, t, status = null) {
  const others = (status?.connections || []).filter((c) => c.id !== status?.connection_id);
  const taken = new Set(others.map((c) => c.location_id));
  return [
    ...(others.length ? [] : [{ value: null, label: t('Non scelta (come finora)', 'Not chosen (as so far)') }]),
    ...(locations || []).filter((l) => !taken.has(l.id))
      .map((l) => ({ value: l.id, label: l.is_default ? `${l.name} · ${t('principale', 'main')}` : l.name })),
  ];
}

/** Il nome di un collegamento nell'elenco: la sua sede, o «tutte le sedi». */
export function connectionLabel(conn, locations, t) {
  const loc = (locations || []).find((l) => l.id === conn?.location_id);
  return loc ? loc.name : t('Tutte le sedi', 'All locations');
}

/** I collegamenti del salone, uno per sede collegata: etichetta e stato di ognuno. */
export function connectionRows(status, locations, t) {
  return (status?.connections || []).map((c) => ({
    id: c.id,
    primary: !!c.primary,
    label: connectionLabel(c, locations, t),
    state: linkState(c),
    tone: stateText(c, t).tone,
    problems: (c.ops?.blocked || 0) + (c.ops?.failed || 0),
    selected: c.id === status?.connection_id,
  }));
}

/** «Collega un'altra sede»: si mostra solo con più sedi e un collegamento già fatto.
 *  { show, free: [sedi non collegate], blocked: motivo | '' } — con un collegamento
 *  che vale per tutte le sedi si chiede prima di sceglierne la sede. */
export function addConnectionState(status, locations, t) {
  const conns = status?.connections || [];
  const used = new Set(conns.map((c) => c.location_id));
  const free = (locations || []).filter((l) => !used.has(l.id));
  const show = hasLocationChoice(locations) && conns.some((c) => c.paired) && free.length > 0;
  const blocked = conns.some((c) => c.location_id == null)
    ? t('Prima scegli la sede del collegamento che c’è già («Sede collegata» qui sotto): con più sedi collegate ognuna ha la sua.',
      'First choose the location of the existing link («Linked location» below): with more linked locations each one has its own.')
    : '';
  return { show, free, blocked };
}

/** Lo stato da mostrare nella riga di Impostazioni: con più sedi collegate quello
 *  che chiede più attenzione (spento, poi senza login, poi da collegare). */
export function overallLinkState(status) {
  const conns = status?.connections || [];
  if (conns.length < 2) return linkState(status);
  const states = conns.map(linkState);
  return ['offline', 'no_login', 'unpaired'].find((s) => states.includes(s)) || 'ok';
}

/** Cosa succede con la sede scelta (o senza), detto al titolare. Le visite già
 *  sul gestionale restano allineate: lo si dice, così il cambio non spaventa. */
export function locationHint(status, locations, t) {
  const chosen = (locations || []).find((l) => l.id === status?.location_id);
  if (!chosen) {
    return t('Le prenotazioni prese sul gestionale arrivano nella sede principale, e sul gestionale si scrivono le visite di tutte le sedi. Scegli la sede collegata perché si scrivano solo le sue.',
      'Bookings made in the front-desk software land in the main location, and visits of every location are written to the software. Choose the linked location so that only its visits are written.');
  }
  const written = chosen.is_default
    ? t(`le visite di ${chosen.name} e quelle senza sede`, `visits of ${chosen.name} and those without a location`)
    : t(`solo le visite di ${chosen.name}`, `only visits of ${chosen.name}`);
  return t(`Le prenotazioni prese sul gestionale arrivano in ${chosen.name}; sul gestionale si scrivono ${written}. Le visite che ci sono già restano allineate.`,
    `Bookings made in the front-desk software land in ${chosen.name}; ${written} are written to the software. Visits already there stay in sync.`);
}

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
    sub: t('Segui i passi qui sotto sul computer della reception: bastano pochi minuti.',
      'Follow the steps below on the front-desk computer: it takes a few minutes.'),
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
    title: t('Serve il login al gestionale', 'Front-desk software login needed'),
    sub: t('Il plugin è acceso ma non entra nel gestionale: clicca l’icona YouRang in Chrome e inserisci email e password del gestionale.',
      'The plugin is on but cannot sign in to the front-desk software: click the YouRang icon in Chrome and enter its email and password.'),
  };
  return {
    tone: 'ok',
    title: t('Collegato e in tempo reale', 'Connected, real time'),
    sub: (status.treatwell_user ? status.treatwell_user + ' · ' : '')
      + (status.last_change_at ? t('ultima modifica dal gestionale ', 'last change from the front-desk software ') + fmt(status.last_change_at) : t('in ascolto delle modifiche', 'listening for changes')),
  };
}

export const TONE_COLOR = { ok: 'var(--ok)', warn: 'var(--warn)', danger: 'var(--danger)', muted: 'var(--muted-2)' };

/** 'chrome' | 'edge' | 'other': il plugin si installa solo nei browser Chromium. */
export function browserKind(ua = globalThis.navigator?.userAgent || '') {
  if (/Edg\//.test(ua)) return 'edge';
  if (/Chrome\//.test(ua) && !/OPR\/|SamsungBrowser|Mobile/.test(ua)) return 'chrome';
  return 'other';
}

/** -1, 0, 1 fra due versioni «3.1.0». */
export function compareVersions(a, b) {
  const pa = String(a || '0').split('.').map(Number);
  const pb = String(b || '0').split('.').map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d > 0 ? 1 : -1;
  }
  return 0;
}

/** L'aggiornamento del plugin da proporre: { from, to, here } oppure null.
 *  `here`: è il plugin di questo Chrome. Altrimenti è quello che lavora sul
 *  computer della reception: chi apriva il pannello da un altro computer non
 *  sapeva che era rimasto a una versione vecchia. */
export function pluginUpdate(plugin, status, latest) {
  const old = (version) => !!version && !!latest?.version && compareVersions(version, latest.version) < 0;
  if (old(plugin?.version)) return { from: plugin.version, to: latest.version, here: true };
  if (status?.paired && old(status.plugin_version)) return { from: status.plugin_version, to: latest.version, here: false };
  return null;
}

/** Il plugin di questo Chrome: {version, paired, …} oppure null se non c'è. */
export function pingPlugin(chromeObj = globalThis.chrome, timeoutMs = 1500) {
  const send = chromeObj?.runtime?.sendMessage;
  if (typeof send !== 'function') return Promise.resolve(null);
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), timeoutMs);
    try {
      send.call(chromeObj.runtime, TREATWELL_EXTENSION_ID, { type: 'ping' }, (res) => {
        clearTimeout(timer);
        void chromeObj.runtime.lastError;
        resolve(res?.ok ? res : null);
      });
    } catch {
      clearTimeout(timer);
      resolve(null);
    }
  });
}

/** Passi dell'installazione guidata, ciascuno fatto o da fare, in base a quello che si vede da qui. */
export function installSteps({ browser, plugin, status }) {
  const paired = !!status?.paired;
  const online = paired && !!status?.online;
  const installed = !!plugin || online;
  return [
    { key: 'browser', done: browser !== 'other' || online },
    { key: 'download', done: installed },
    { key: 'install', done: installed },
    { key: 'pair', done: paired },
    { key: 'login', done: paired && !!status?.treatwell_logged_in },
    { key: 'keep', done: online && !!status?.treatwell_logged_in },
  ];
}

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

/** Quante righe del gestionale non sono ancora abbinate. */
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
