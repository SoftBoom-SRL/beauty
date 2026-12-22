// useLeaveGuard — chi ha qualcosa di non salvato chiede prima di sparire: il
// pannello della visita (Esc, la «x», un clic su un'altra visita, «Prenota»), la
// scheda di un'operatrice, una regola, una pagina di impostazioni. Prima la nota
// scritta durante la telefonata spariva in silenzio (09-13), e con lei i turni
// di chi premeva la freccia «indietro» (11-08 della revisione del 22/12/2026).
import { useCallback, useEffect, useRef, useState } from 'react';
import { useDash } from '../ctx.jsx';
import { useLatest } from './useLatest.js';

const once = (go) => { let gone = false; return () => { if (!gone) { gone = true; go(); } }; };

/** `pending()`: c'è qualcosa da salvare (si legge al momento). `page`: è una
 *  pagina e non un modale, quindi sente anche la barra laterale (`setTab`).
 *  `about`: di che cosa è la bozza (l'operatrice, la sede); quando cambia si
 *  torna a chiedere. Ritorna `asking` (la domanda è aperta, `ui/UnsavedDialog`)
 *  con `stay()` (si resta) e `discard()` (si va senza salvare), `leave(go)` per
 *  chi esce facendo anche altro e `leaveNow(go)` per chi ha già finito, come dopo
 *  un annullamento. */
export function useLeaveGuard(pending, { page = false, about = null } = {}) {
  const { guardModal, guardPage } = useDash();
  const guard = page ? guardPage : guardModal;
  const pendingRef = useLatest(pending);
  const free = useRef(false);               // si è già risposto: non si richiede
  const [next, setNext] = useState(null);   // { go }: dove si stava andando
  const leave = useCallback((go) => {
    if (free.current || !pendingRef.current()) go();
    else setNext({ go: once(go) });
  }, [pendingRef]);
  const leaveNow = useCallback((go) => { free.current = true; setNext(null); go(); }, []);
  useEffect(() => { free.current = false; }, [about]);
  useEffect(() => guard?.(leave), [guard, leave]);
  /* Salvato (dalla domanda, o da un «Salva» premuto un attimo prima di Esc), o
   * chiusa altrove la visita: non resta niente da chiedere, si va. */
  useEffect(() => { if (next && !pendingRef.current()) leaveNow(next.go); });
  return { asking: !!next, stay: () => setNext(null), discard: () => leaveNow(next.go), leave, leaveNow };
}
