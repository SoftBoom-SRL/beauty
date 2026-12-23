// sendOnce.js — una richiesta mandata due volte si registra una volta sola.
//
// La rete cade dopo che il server ha registrato la vendita e prima che arrivi la
// risposta: a video c'è «Errore di rete», il carrello è ancora pieno e chi è in
// cassa ripreme. Erano due vendite, due scarichi di magazzino, due ricariche (03-17
// e 10-03 della revisione del 22/12/2026); per la cliente che prenota dall'app erano
// due visite (12-02). Ogni invio porta quindi una chiave (`request_key`), che resta la
// stessa finché non si sa com'è andato: il server la riconosce e risponde con quello
// che aveva già registrato (backend, `core/once.py`).

/* Un invio di cui non si sa l'esito si riconosce per dieci minuti: chi torna dopo
 * un'ora sta incassando un'altra cosa. */
export const UNKNOWN_FOR_MS = 10 * 60 * 1000;
const STORE = 'youty:invii';

/* Gli invii senza risposta: { che cosa: { key, at, about } }. In sessionStorage, così
 * ricaricare la pagina (il primo rimedio quando la rete cade) non li perde. */
let waiting = {};
try { waiting = JSON.parse(sessionStorage.getItem(STORE)) || {}; } catch { /* mai usato, o storage bloccato */ }
const save = () => {
  try { sessionStorage.setItem(STORE, JSON.stringify(waiting)); } catch { /* resta in memoria */ }
};
const remember = (what, sent) => {
  if (sent) waiting[what] = sent; else delete waiting[what];
  save();
};

/* Non crypto.randomUUID: c'è solo in https e su localhost, e una prova da un
 * tablet in rete locale è in http. */
const newKey = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join('');

/** Dopo questo errore non si sa se il server ha registrato: la rete caduta, un 5xx. Un
 *  rifiuto (4xx) è una risposta: non è stato registrato niente. */
export const leftUnknown = (err) => !(err?.status < 500);

/** Manda `send(request_key)` e ne ritorna la risposta. `what`: che cosa si manda
 *  («pos», «top-up:12»): un secondo invio della stessa cosa ripete la chiave del
 *  primo se il primo non ha avuto risposta; dopo una risposta, anche un rifiuto, il
 *  prossimo invio è nuovo. `about`: che cosa ricordare dell'invio finché non si sa
 *  com'è andato (lo rende `unanswered`). */
export async function sendOnce(what, send, { about = null, now = Date.now() } = {}) {
  const before = waiting[what];
  const key = before && now - before.at < UNKNOWN_FOR_MS ? before.key : newKey();
  remember(what, { key, at: now, about });
  try {
    const res = await send(key);
    remember(what, null);
    return res;
  } catch (err) {
    if (!leftUnknown(err)) remember(what, null);
    throw err;
  }
}

/** Gli invii il cui nome comincia per `prefix` di cui non si sa l'esito, dal più
 *  recente: [{ what, about }]. Per chi può chiedere al server se ci sono. */
export function unanswered(prefix, now = Date.now()) {
  return Object.entries(waiting)
    .filter(([what, sent]) => what.startsWith(prefix) && now - sent.at < UNKNOWN_FOR_MS)
    .sort((a, b) => b[1].at - a[1].at)
    .map(([what, sent]) => ({ what, about: sent.about }));
}

/** Com'è andata si è saputo per un'altra via: gli invii `prefix…` non sono più in sospeso. */
export function forgetSent(prefix) {
  waiting = Object.fromEntries(Object.entries(waiting).filter(([what]) => !what.startsWith(prefix)));
  save();
}
