// useSettling.js — dopo un pagamento su Stripe: si rilegge finché il server non lo sa.
import React from 'react';

const WAITS = [2, 4, 8, 16, 32];   // i secondi fra una lettura e l'altra: un minuto in tutto

/** Finché `pending` è vero richiama `reload`, sempre più di rado; `data` è quello che
 *  arriva a ogni lettura. Stripe riporta la cliente nell'app e avvisa il server per
 *  conto suo, di solito un attimo dopo: chi aveva appena pagato trovava «Da pagare ·
 *  Paga ora», e lì restava (nota dell'area 12, revisione del 22/12/2026). */
export function useSettling(pending, data, reload) {
  const reads = React.useRef(0);
  React.useEffect(() => {
    if (!pending || reads.current >= WAITS.length) return undefined;
    const id = setTimeout(() => { reads.current += 1; reload(); }, WAITS[reads.current] * 1000);
    return () => clearTimeout(id);
  }, [pending, data, reload]);
}
