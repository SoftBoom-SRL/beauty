// Negozio online — sottosezioni (ctx subTab): ordini / vetrina / impostazioni.
// Il negozio è spento di serie: finché il titolare non lo accende (con Stripe
// collegato) le clienti non vedono niente, e qui si legge perché.
import { useCallback, useState } from 'react';
import { EmptyState, Icon, toastApiError } from '@youty/shared';
import { useDash, useLive } from '../../ctx.jsx';
import SubTabs from '../../ui/SubTabs.jsx';
import { useResource } from '../../hooks/useResource.js';
import { shopApi } from '../../api/shop.js';
import OrdiniSub from './OrdiniSub.jsx';
import VetrinaSub from './VetrinaSub.jsx';
import ImpostazioniSub from './ImpostazioniSub.jsx';

export default function NegozioSection() {
  const { t, subTab, setSubTab, fireToast, hasScope, session } = useDash();
  const isOwner = !!session?.is_owner;
  const canSell = hasScope('sales');
  const sub = subTab || 'ordini';

  const [tick, setTick] = useState(0);
  const reloadSettings = useCallback(() => setTick((n) => n + 1), []);
  const { data: settings, setData: setSettings } = useResource(() => shopApi.settings(), [tick], {
    enabled: canSell,
    onError: (err) => toastApiError(err, fireToast, t),
  });

  /* Ordini pagati e rimborsi da un'altra postazione o dal webhook di Stripe:
   * la lista si ricarica da sola (eventi `shop.*` del feed live). */
  const [liveTick, setLiveTick] = useState(0);
  useLive(/^shop\./, () => setLiveTick((n) => n + 1));

  if (!canSell) {
    return (
      <div className="dk-page">
        <EmptyState icon="lock" title={t('Negozio online', 'Online shop')}
          sub={t('Serve il permesso Vendite per vedere ordini e vetrina.', 'You need the Sales permission to see orders and showcase.')} />
      </div>
    );
  }

  const tabs = [
    ['ordini', t('Ordini', 'Orders')],
    ['vetrina', t('Vetrina', 'Showcase')],
    ['impostazioni', t('Impostazioni', 'Settings')],
  ];

  return (
    <div className="dk-page" style={{ maxWidth: 1080 }}>
      <SubTabs tabs={tabs} value={sub} onChange={setSubTab} />
      {settings && !settings.open && <ClosedBanner settings={settings} isOwner={isOwner} onSettings={() => setSubTab('impostazioni')} t={t} />}
      {sub === 'ordini' && <OrdiniSub isOwner={isOwner} liveTick={liveTick} />}
      {sub === 'vetrina' && <VetrinaSub settings={settings} liveTick={liveTick} />}
      {sub === 'impostazioni' && (
        <ImpostazioniSub settings={settings} isOwner={isOwner}
          onSaved={(s) => { setSettings(s); reloadSettings(); }} />
      )}
    </div>
  );
}

/* Perché le clienti non vedono il negozio: spento, oppure acceso ma senza Stripe. */
function ClosedBanner({ settings, isOwner, onSettings, t }) {
  const stripeOff = settings.enabled && !settings.payments_ready;
  const msg = stripeOff
    ? t('Il negozio è acceso, ma Stripe non è collegato: le clienti non lo vedono finché il titolare non collega Stripe in Impostazioni → Pagamenti.',
      'The shop is on, but Stripe is not connected: clients cannot see it until the owner connects Stripe in Settings → Payments.')
    : t('Il negozio online è spento: le clienti non lo vedono nella web app. Prepara la vetrina e, quando sei pronta, accendilo.',
      'The online shop is off: clients do not see it in the web app. Prepare the showcase and switch it on when ready.');
  return (
    <div className="dk-card" style={{ padding: '14px 18px', marginBottom: 18, display: 'flex', alignItems: 'center', gap: 12, background: stripeOff ? 'var(--warn-tint)' : 'var(--surface-2)' }}>
      <Icon name={stripeOff ? 'alert' : 'info'} size={18} color={stripeOff ? 'var(--warn)' : 'var(--muted)'} />
      <div className="t-sm" style={{ flex: 1, color: 'var(--ink-2)' }}>{msg}</div>
      {isOwner && !stripeOff && (
        <button className="dk-btn dk-btn--soft" style={{ flexShrink: 0 }} onClick={onSettings}>{t('Impostazioni', 'Settings')}</button>
      )}
    </div>
  );
}
