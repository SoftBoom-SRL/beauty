// api/sendOnce.js — un incasso mandato due volte si registra una volta sola.
//
// La rete cade dopo che il server ha registrato la vendita e prima che arrivi la
// risposta: a video c'è «Errore di rete», il carrello è ancora pieno e chi è in
// cassa ripreme. Erano due vendite, due scarichi di magazzino, due ricariche (03-17
// e 10-03 della revisione del 22/12/2026). Ogni invio porta quindi una chiave
// (`request_key`), che resta la stessa finché non si sa com'è andato: il server la
// riconosce e risponde con quello che aveva già registrato (backend, `core/once.py`).
import { ApiError } from '@youty/shared';

/* Un invio di cui non si sa l'esito si riconosce per dieci minuti: chi torna dopo
 * un'ora sta incassando un'altra cosa. */
export const UNKNOWN_FOR_MS = 10 * 60 * 1000;
const STORE = 'youty:invii';

/* Gli invii senza risposta: { che cosa: { key, at } }. In sessionStorage, così
 * ricaricare la pagina (il primo rimedio quando la rete cade) non li perde. */
let waiting = {};
try { waiting = JSON.parse(sessionStorage.getItem(STORE)) || {}; } catch { /* mai usato, o storage bloccato */ }
const remember = (what, sent) => {
  if (sent) waiting[what] = sent; else delete waiting[what];
  try { sessionStorage.setItem(STORE, JSON.stringify(waiting)); } catch { /* resta in memoria */ }
};

/* Non crypto.randomUUID: c'è solo in https e su localhost, e una prova da un
 * tablet in rete locale è in http. */
const newKey = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, '0')).join('');

/** Manda `send(request_key)` e ne ritorna la risposta. `what`: che cosa si incassa
 *  («pos», «top-up:12»): un secondo invio della stessa cosa ripete la chiave del
 *  primo se il primo non ha avuto risposta. Un errore del server (4xx) è una
 *  risposta: non è stato registrato niente e il prossimo invio è nuovo. */
export async function sendOnce(what, send, now = Date.now()) {
  const before = waiting[what];
  const key = before && now - before.at < UNKNOWN_FOR_MS ? before.key : newKey();
  remember(what, { key, at: now });
  try {
    const res = await send(key);
    remember(what, null);
    return res;
  } catch (err) {
    if (err instanceof ApiError && err.status < 500) remember(what, null);
    throw err;
  }
}
