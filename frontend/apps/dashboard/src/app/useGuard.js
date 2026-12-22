// useGuard — il posto dove chi ha qualcosa di non salvato si fa sentire. Si
// registra con `guard(ask)` (di solito con `useLeaveGuard`); chi sta per portarlo
// via passa da `leave(go)`: `ask` chiede e chiama `go` quando si può andare.
import { useCallback, useRef } from 'react';

export function useGuard() {
  const asked = useRef(null);
  const guard = useCallback((ask) => {
    asked.current = ask;
    return () => { if (asked.current === ask) asked.current = null; };
  }, []);
  const leave = useCallback((go) => { if (asked.current) asked.current(go); else go(); }, []);
  return [guard, leave];
}
