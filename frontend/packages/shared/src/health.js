// health.js — la dichiarazione di salute mentre la si scrive, uguale in salone e
// nell'app della cliente: la bozza, le modifiche da salvare e che cosa fare se nel
// frattempo la dichiarazione è cambiata altrove. Regole pure, provate in
// packages/shared/test/health.test.js.
//
// Una bozza è { form, base, theirs, news }: `base` è la copia da cui si è partiti,
// e le modifiche si contano su quella. Contarle sulla copia riletta cancellava
// l'allergia al lattice che la cliente aveva appena dichiarato dall'app: nel
// modulo aperto prima il campo era vuoto, quindi risultava «svuotato», e con la
// data nuova il server non vedeva il conflitto (11-02 della revisione del 22/12/2026).

const FIELDS = ['allergies', 'sensitivities', 'contraindications', 'medications', 'pregnancy', 'notes'];
const written = (value) => String(value || '').trim();

/** Tutti i campi della dichiarazione, mai undefined. */
export const healthForm = (health) => Object.fromEntries(FIELDS.map((f) => [f, (health && health[f]) || '']));

/** La bozza che parte dalla dichiarazione salvata (o da nessuna). */
export const healthDraft = (health) => ({ form: healthForm(health), base: health || null, theirs: {}, news: [] });

/** La bozza dopo aver scritto in un campo. */
export const writeHealth = (draft, field, value) => ({ ...draft, form: { ...draft.form, [field]: value } });

/**
 * Il corpo del salvataggio: i campi cambiati e la data della copia da cui si è
 * partiti (null = non ce n'era una): se la dichiarazione è cambiata altrove il
 * server risponde 412, non sovrascrive. null se non è cambiato niente; con
 * `always` si manda comunque la data: chi firma conferma la dichiarazione che ha
 * davanti, anche senza toccarla.
 */
export function healthBody({ form, base }, { always = false } = {}) {
  const before = healthForm(base);
  const body = {};
  for (const f of FIELDS) {
    if (written(form[f]) !== written(before[f])) body[f] = written(form[f]);
  }
  if (!Object.keys(body).length && !always) return null;
  return { ...body, expected_updated_at: base?.updated_at || null };
}

/**
 * La bozza quando la dichiarazione salvata è diventata `fresh`: i campi che chi
 * scrive non ha toccato prendono il valore nuovo, i suoi restano. `news` sono i
 * campi cambiati altrove; `theirs` ha, per quelli cambiati da tutti e due, che
 * cosa è stato scritto di là (da mostrare: l'ultima parola è di chi salva).
 */
export function rebaseHealth(draft, fresh) {
  if ((draft.base?.updated_at || null) === (fresh?.updated_at || null)) return draft;
  const before = healthForm(draft.base);
  const now = healthForm(fresh);
  const form = {};
  const theirs = {};
  const news = [];
  for (const f of FIELDS) {
    const mine = written(draft.form[f]) !== written(before[f]);
    const changed = written(now[f]) !== written(before[f]);
    form[f] = mine ? draft.form[f] : now[f];
    if (mine && (changed || f in draft.theirs) && written(now[f]) !== written(form[f])) theirs[f] = now[f];
    if (changed || draft.news.includes(f)) news.push(f);
  }
  return { form, base: fresh || null, theirs, news };
}
