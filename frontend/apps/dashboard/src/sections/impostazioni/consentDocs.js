// consentDocs.js — logica pura di Impostazioni → «Moduli e consensi» (provata
// in test/consensi.test.js): il modulo dell'editor, il corpo del salvataggio
// (solo i campi cambiati) e l'avviso della versione nuova.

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
    `Già firmato ${original.signatures_count} volte: cambiando il testo nasce la versione ${next}. Chi ha firmato la versione ${original.version} resta con quella, che resta leggibile.`,
    `Already signed ${original.signatures_count} times: changing the text creates version ${next}. Whoever signed version ${original.version} keeps that one, which stays readable.`,
  );
}
