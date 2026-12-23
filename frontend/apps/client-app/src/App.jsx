import React, { useEffect } from 'react';
import { LangProvider, Toast } from '@youty/shared';
import { AppProvider, useApp } from './ctx.jsx';
import { brandVars } from './theme.js';
import { hasNav, isPersonal, screenFor } from './routes.js';
import AuthFlow from './screens/auth/AuthFlow.jsx';
import NavBar from './components/NavBar.jsx';
import Utility from './components/Utility.jsx';
import Hook from './screens/Hook.jsx';
import Privacy from './screens/Privacy.jsx';
import { clearCart } from './hooks/useCart.js';

/* Il primo segmento del path è lo slug del salone (vedi shared/salon.js), il
 * secondo sceglie la pagina: /<slug> è l'app, /<slug>/hook il form contatti,
 * /<slug>/privacy l'informativa generata.
 * Letto una volta sola: l'app non naviga via URL. */
const PAGE = window.location.pathname.split('/').filter(Boolean)[1] || '';

export default function App() {
  return (
    <LangProvider>
      <AppProvider>
        <Root />
      </AppProvider>
    </LangProvider>
  );
}

export function Root() {
  const { t, brand, brandError, reloadBrand, session, view, viewParams, toastProps, authOpen, openAuth, closeAuth, setView, fireToast } = useApp();

  /* Ritorno dal pagamento della caparra (Stripe Checkout rimanda a
   * /<slug>?deposit=paid|cancelled&appointment=<id>): si avvisa una volta sola e si
   * ripulisce la query, così un refresh non ripete il messaggio. `paid`, qui e per
   * gli ordini, è quello che ha pagato: vedi useSettling.js. */
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get('deposit');
    if (!outcome) return;
    if (outcome === 'paid') {
      fireToast({ msg: t('Caparra ricevuta, grazie! Ci vediamo in salone.', 'Deposit received, thank you! See you at the salon.'), icon: 'check' });
      setView('home', { paid: Number(params.get('appointment')) });
    } else fireToast({ msg: t('Pagamento non completato: puoi riprovare dalle tue prenotazioni.', 'Payment not completed: you can try again from your bookings.'), icon: 'info' });
    params.delete('deposit');
    params.delete('appointment');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? '?' + qs : ''));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  /* Ritorno dal pagamento di un ordine del negozio (Stripe Checkout rimanda a
   * /<slug>?shop=paid|cancelled&order=<id>): pagato, il carrello si svuota e si
   * aprono i suoi ordini; non completato, si torna al carrello, che è ancora lì. */
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get('shop');
    if (!outcome) return;
    if (outcome === 'paid') {
      clearCart();
      // Nessun messaggio parte ancora verso la cliente quando l'ordine è pronto
      // o spedito: si promette solo quello che c'è, «I miei ordini».
      fireToast({ msg: t('Ordine ricevuto, grazie! Puoi seguirlo in «I miei ordini».', 'Order received, thank you! You can follow it in «My orders».'), icon: 'check' });
      setView('ordini', { from: 'home', paid: Number(params.get('order')) });
    } else {
      fireToast({ msg: t('Pagamento non completato: il carrello ti aspetta.', 'Payment not completed: your cart is still here.'), icon: 'info' });
      setView('carrello');
    }
    params.delete('shop');
    params.delete('order');
    const qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? '?' + qs : ''));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const gated = !session && isPersonal(view);   // vedi routes.js
  useEffect(() => {
    if (!gated) return;
    // La destinazione va RICORDATA: `openAuth()` senza callback buttava via
    // dove la cliente stava andando (e i suoi parametri — l'appuntamento da
    // spostare, il servizio per la lista d'attesa), così dopo l'accesso si
    // ritrovava sulla home e doveva rifare tutto il percorso da capo.
    // Il meccanismo di ripresa esiste nel contesto: qui lo si collega.
    const target = view;
    const params = viewParams;
    openAuth(() => setView(target, params));
    setView('home');
  }, [gated]); // eslint-disable-line react-hooks/exhaustive-deps

  /* branding boot gate */
  if (!brand) {
    return (
      <div className="app-viewport">
        <div className="app-frame" style={{ alignItems: 'center', justifyContent: 'center', gap: 16, padding: 30 }}>
          {brandError ? (
            <React.Fragment>
              <div className="t-h3" style={{ textAlign: 'center' }}>{t('Impossibile caricare il salone', 'Could not load the salon')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)', textAlign: 'center' }}>{brandError}</div>
              <button className="btn btn--primary press" onClick={reloadBrand}>{t('Riprova', 'Retry')}</button>
            </React.Fragment>
          ) : (
            <React.Fragment>
              <div className="skel" style={{ width: 72, height: 72, borderRadius: 99 }} />
              <div className="skel" style={{ width: 160, height: 20 }} />
            </React.Fragment>
          )}
        </div>
      </div>
    );
  }

  const vars = brandVars(brand);

  /* Form pubblico: niente shell, niente navbar, niente gate di sessione. */
  if (PAGE === 'hook' || PAGE === 'privacy') {
    return (
      <div className="app-viewport">
        <div className="app-frame" style={{ ...vars, fontFamily: 'var(--sans)' }}>
          <div className="scroll" style={{ flex: 1, minHeight: 0, background: 'var(--paper-0)' }}>
            {PAGE === 'hook' ? <Hook /> : <Privacy />}
          </div>
          <Toast {...toastProps} />
        </div>
      </div>
    );
  }

  const Screen = screenFor(view);
  const showNav = hasNav(view);
  // Il posto dei pulsanti in alto a destra (Utility.jsx, misurati a schermo): il titolo
  // di ClientSubHead va a capo prima. «Pacchetti & offerte» finiva sotto «IT» e
  // «Accedi» (APP-05 della revisione del 22/12/2026).
  const utilityRoom = !showNav ? '0px' : session ? '111px' : '156px';

  return (
    <div className="app-viewport">
      <div className="app-frame" style={{ ...vars, fontFamily: 'var(--sans)' }}>
        <div className="scroll" style={{ flex: 1, minHeight: 0, background: 'var(--paper-0)', '--utility-room': utilityRoom }}>
          <div style={{ minHeight: '100%', paddingBottom: showNav ? 'calc(var(--safe-bottom) + 78px)' : 0 }}>
            <Screen />
          </div>
        </div>
        {showNav && <Utility />}
        {showNav && <NavBar />}
        {authOpen && (
          <div style={{ position: 'absolute', inset: 0, zIndex: 200, background: 'var(--paper-0)', display: 'flex', flexDirection: 'column' }}>
            <AuthFlow onClose={closeAuth} />
          </div>
        )}
        <Toast {...toastProps} />
      </div>
    </div>
  );
}
