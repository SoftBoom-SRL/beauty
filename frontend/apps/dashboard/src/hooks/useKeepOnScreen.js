// hooks/useKeepOnScreen.js — un riquadro `fixed` aperto accanto a ciò che si è
// toccato resta dentro la finestra: se sborda in basso risale.
import { useLayoutEffect } from 'react';

const GAP = 8;   // dal bordo della finestra

/**
 * `y` = dove il riquadro (`ref`) vorrebbe stare. L'altezza si conosce solo dopo
 * il disegno, e cambia mentre è aperto (una riga in più, un avviso): si misura
 * a ogni disegno, senza passare da un nuovo stato. Il riquadro mette per sé un
 * `maxHeight: 'calc(100vh - 16px)'`, per le finestre più basse di lui.
 */
export function useKeepOnScreen(ref, y) {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.top = y + 'px';
    const over = el.getBoundingClientRect().bottom - (window.innerHeight - GAP);
    if (over > 0) el.style.top = Math.max(GAP, y - over) + 'px';
  });
}
