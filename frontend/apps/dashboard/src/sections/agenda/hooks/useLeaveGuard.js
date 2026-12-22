// useLeaveGuard — il pannello con qualcosa di non salvato chiede prima di
// chiudersi o di lasciare il posto a un altro (Esc, la «x», un clic su
// un'altra visita, «Prenota», la scheda della cliente). Prima la nota scritta
// durante la telefonata spariva in silenzio (09-13 della revisione del
// 22/12/2026).
import { useCallback, useEffect, useRef, useState } from 'react';
import { useDash } from '../../../ctx.jsx';
import { useLatest } from './useLatest.js';

/** `pending()`: c'è qualcosa da salvare (si legge al momento). Ritorna `asking`
 *  (la domanda è aperta) con `stay()` (si resta nel pannello) e `discard()` (si
 *  va senza salvare), `leave(go)` per chi esce facendo anche altro e
 *  `leaveNow(go)` per chi ha già finito, come dopo un annullamento. */
export function useLeaveGuard(pending) {
  const { guardModal } = useDash();
  const pendingRef = useLatest(pending);
  const free = useRef(false);               // si è già risposto: non si richiede
  const [next, setNext] = useState(null);   // { go }: dove si stava andando
  const leave = useCallback((go) => {
    if (free.current || !pendingRef.current()) go();
    else setNext({ go });
  }, [pendingRef]);
  const leaveNow = useCallback((go) => { free.current = true; setNext(null); go(); }, []);
  useEffect(() => guardModal?.(leave), [guardModal, leave]);
  /* Salvato (dalla domanda, o da un «Salva» premuto un attimo prima di Esc), o
   * chiusa altrove la visita: non resta niente da chiedere, si va. */
  useEffect(() => { if (next && !pendingRef.current()) leaveNow(next.go); });
  return { asking: !!next, stay: () => setNext(null), discard: () => leaveNow(next.go), leave, leaveNow };
}
