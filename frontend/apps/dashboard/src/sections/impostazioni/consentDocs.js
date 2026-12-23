// consentDocs.js — logica pura di Impostazioni → «Moduli e consensi» (provata
// in test/consensi.test.js): il modulo dell'editor, il corpo del salvataggio
// (solo i campi cambiati), l'avviso della versione nuova e gli interruttori
// della web app (spenti di serie).

import { counted } from '../../ui/counted.js';

const TEXT_FIELDS = ['title_it', 'title_en', 'body_it', 'body_en', 'warnings_it', 'warnings_en'];

export const emptyDocForm = () => ({
  kind: 'informed',
  title_it: '', title_en: '', body_it: '', body_en: '', warnings_it: '', warnings_en: '',
  requires_signature: true,
  service_ids: [],
});

export const docForm = (doc) => ({
  kind: doc.kind,
  ...Object.fromEntries(TEXT_FIELDS.map((f) => [f, doc[f] || ''])),
  requires_signature: !!doc.requires_signature,
  service_ids: [...(doc.service_ids || [])],
});

/** Cosa manca per salvare ('' = niente). */
export function docProblems(form, t) {
  if (!form.title_it.trim()) return t('Scrivi il titolo del modulo', 'Write the form title');
  if (!form.body_it.trim()) return t('Scrivi il testo del modulo', 'Write the form text');
  return '';
}

const sameIds = (a, b) => [...(a || [])].sort((x, y) => x - y).join(',') === [...(b || [])].sort((x, y) => x - y).join(',');

/**
 * Il corpo da mandare: tutto per un modulo nuovo; per uno esistente solo i
 * campi cambiati (null se nessuno), così servizi e testo si distinguono e il
 * server crea una versione nuova solo quando cambia davvero il testo firmato.
 */
export function docBody(form, original) {
  const clean = {
    kind: form.kind,
    ...Object.fromEntries(TEXT_FIELDS.map((f) => [f, (form[f] || '').trim()])),
    requires_signature: !!form.requires_signature,
    service_ids: [...(form.service_ids || [])],
  };
  if (!original) return clean;
  const body = {};
  for (const f of ['kind', ...TEXT_FIELDS, 'requires_signature']) {
    const before = f === 'requires_signature' ? !!original[f] : f === 'kind' ? original[f] : (original[f] || '').trim();
    if (clean[f] !== before) body[f] = clean[f];
  }
  if (!sameIds(clean.service_ids, original.service_ids)) body.service_ids = clean.service_ids;
  return Object.keys(body).length ? body : null;
}

/** Cambia il testo firmato? (servizi e archivio no) */
export const changesSignedText = (body) => !!body && Object.keys(body).some((k) => k !== 'service_ids' && k !== 'is_active');

/** L'avviso nell'editor di un modulo già firmato. */
export function versionNotice(original, t) {
  if (!original?.signatures_count) return '';
  const next = original.version + 1;
  return t(
    `Già firmato ${counted(original.signatures_count, t, ['volta', 'time'], ['volte', 'times'])}: cambiando il testo nasce la versione ${next}. Chi ha firmato la versione ${original.version} resta con quella, che resta leggibile.`,
    `Already signed ${counted(original.signatures_count, t, ['volta', 'time'], ['volte', 'times'])}: changing the text creates version ${next}. Whoever signed version ${original.version} keeps that one, which stays readable.`,
  );
}

/** Gli interruttori della web app (GET /api/consents/settings), spenti finché non si sa. */
export const appSwitches = (settings) => ({
  app: !!settings?.app_enabled,
  health: !!settings?.app_enabled && !!settings?.app_health,
});

/**
 * L'avviso quando ci sono moduli in uso ma «Privacy e consensi» è spento
 * nell'app: le clienti non li vedono, si firmano solo in salone. '' se non serve
 * (impostazioni non ancora lette, app accesa, nessun modulo in uso).
 */
export function appOffNotice(settings, list, t) {
  if (!settings || settings.app_enabled) return '';
  if (!(Array.isArray(list) ? list : []).some((d) => d.is_active)) return '';
  return t(
    'Le clienti non vedono questi moduli nell’app: per ora si firmano solo in salone (tablet o cartaceo). Per farli firmare anche dall’app accendi «Privacy e consensi nell’app» qui sopra.',
    'Clients do not see these forms in the app: for now they are signed only in the salon (tablet or paper). To have them signed in the app too, turn on “Privacy & consents in the app” above.',
  );
}

/**
 * Cosa mostra l'elenco dei moduli: `loading` (null), `error` (il caricamento è
 * fallito), `empty`, `list`. L'errore non diventa «Nessun modulo»: il
 * titolare, credendo di non averne, rifaceva l'informativa che c'era già e le
 * clienti se ne trovavano due da firmare.
 */
export function listState(list) {
  if (list === null || list === undefined) return 'loading';
  if (list === 'error') return 'error';
  return list.length ? 'list' : 'empty';
}
