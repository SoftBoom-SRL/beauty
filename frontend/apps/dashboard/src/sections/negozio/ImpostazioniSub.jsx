// ImpostazioniSub.jsx — accensione del negozio, consegne, spedizione, condizioni
// e mail degli ordini. Le scrive il titolare (gli altri le leggono). Il negozio
// si accende solo con Stripe collegato: il server lo rifiuta con un messaggio.
import { useEffect, useState } from 'react';
import { cleanAmount, Icon, numberField, Toggle, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { shopApi } from '../../api/shop.js';
import { settingsBody } from './lib.js';

const toDraft = (s, lang) => ({
  pickup_enabled: !!s.pickup_enabled,
  shipping_enabled: !!s.shipping_enabled,
  shipping_cost: numberField(s.shipping_cost ?? '0', lang),
  free_shipping_over: numberField(s.free_shipping_over, lang),
  terms_it: s.terms_it || '',
  terms_en: s.terms_en || '',
  notify_email: s.notify_email || '',
});

export default function ImpostazioniSub({ settings, isOwner, onSaved }) {
  const { t, lang, fireToast, setTab } = useDash();
  const [draft, setDraft] = useState(() => (settings ? toDraft(settings, lang) : null));
  const [busy, setBusy] = useState(false);
  // Le impostazioni arrivano dopo il primo render: il modulo parte da lì.
  useEffect(() => { if (settings && !draft) setDraft(toDraft(settings, lang)); }, [settings]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!settings || !draft) return <div className="skel" style={{ height: 320, borderRadius: 16 }} />;
  const set = (patch) => setDraft((d) => ({ ...d, ...patch }));
  const ro = !isOwner;

  /* `resetDraft` falso per l'interruttore: accendere il negozio non deve
   * buttare via le modifiche del modulo ancora da salvare. */
  const save = async (body, okMsg, resetDraft = true) => {
    if (busy) return;
    setBusy(true);
    try {
      const saved = await shopApi.saveSettings(body);
      if (resetDraft) setDraft(toDraft(saved, lang));
      onSaved(saved);
      fireToast({ msg: okMsg, icon: 'check' });
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally { setBusy(false); }
  };

  const switchShop = (on) => save({ enabled: on }, on
    ? t('Negozio online acceso: le clienti lo trovano nella web app', 'Online shop on: clients find it in the web app')
    : t('Negozio online spento', 'Online shop off'), false);

  const row = (label, sub, control) => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '12px 0', borderTop: '1px solid var(--hair)' }}>
      <div style={{ flex: 1 }}>
        <div style={{ fontWeight: 600 }}>{label}</div>
        {sub && <div className="t-sm" style={{ color: 'var(--muted)' }}>{sub}</div>}
      </div>
      {control}
    </div>
  );

  return (
    <div style={{ display: 'grid', gap: 16, maxWidth: 720 }}>
      {ro && (
        <div className="t-sm" style={{ color: 'var(--muted)' }}>
          <Icon name="lock" size={13} /> {t('Le impostazioni del negozio le cambia il titolare.', 'The owner changes the shop settings.')}
        </div>
      )}

      <div className="dk-card" style={{ padding: '6px 20px 10px' }}>
        {row(
          t('Negozio online', 'Online shop'),
          settings.payments_ready
            ? t('Acceso, le clienti vedono «Negozio» nella web app e pagano con carta (Stripe).', 'When on, clients see «Shop» in the web app and pay by card (Stripe).')
            : t('Per accenderlo serve Stripe collegato (Impostazioni → Pagamenti): i soldi vanno sul conto del salone.', 'Stripe must be connected to switch it on (Settings → Payments): money goes to the salon account.'),
          <Toggle on={settings.enabled} label={t('Negozio online', 'Online shop')}
            onChange={(on) => { if (!ro) switchShop(on); }} />,
        )}
        {!settings.payments_ready && isOwner && (
          <div style={{ paddingBottom: 10 }}>
            <button className="dk-btn dk-btn--soft" onClick={() => setTab('impostazioni')}><Icon name="wallet" size={15} />{t('Vai a Impostazioni → Pagamenti', 'Go to Settings → Payments')}</button>
          </div>
        )}
      </div>

      <div className="dk-card" style={{ padding: '6px 20px 16px' }}>
        <div className="t-meta" style={{ padding: '12px 0 4px' }}>{t('Consegna', 'Delivery')}</div>
        {row(t('Ritiro in salone', 'Pickup at the salon'), t('La cliente passa a prendere l\'ordine (sede predefinita).', 'The client collects the order (default location).'),
          <Toggle on={draft.pickup_enabled} label={t('Ritiro in salone', 'Pickup')} onChange={(v) => { if (!ro) set({ pickup_enabled: v }); }} />)}
        {row(t('Spedizione', 'Shipping'), t('La cliente scrive l\'indirizzo e paga anche la spedizione.', 'The client enters an address and pays for shipping too.'),
          <Toggle on={draft.shipping_enabled} label={t('Spedizione', 'Shipping')} onChange={(v) => { if (!ro) set({ shipping_enabled: v }); }} />)}
        {draft.shipping_enabled && (
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, paddingTop: 8 }}>
            <div>
              <div className="t-meta" style={{ marginBottom: 5 }}>{t('Costo di spedizione (€)', 'Shipping cost (€)')}</div>
              <input className="dk-input" inputMode="decimal" disabled={ro} value={draft.shipping_cost} onChange={(e) => set({ shipping_cost: cleanAmount(e.target.value, lang) })} />
            </div>
            <div>
              <div className="t-meta" style={{ marginBottom: 5 }}>{t('Gratuita da (€, vuoto = mai)', 'Free from (€, empty = never)')}</div>
              <input className="dk-input" inputMode="decimal" disabled={ro} value={draft.free_shipping_over} onChange={(e) => set({ free_shipping_over: cleanAmount(e.target.value, lang) })} />
            </div>
          </div>
        )}
      </div>

      <div className="dk-card" style={{ padding: '16px 20px' }}>
        <div className="t-meta" style={{ marginBottom: 5 }}>{t('Mail per i nuovi ordini (facoltativa)', 'Email for new orders (optional)')}</div>
        <input className="dk-input" type="email" disabled={ro} value={draft.notify_email} maxLength={254}
          onChange={(e) => set({ notify_email: e.target.value })} placeholder="negozio@salone.it" style={{ marginBottom: 14 }} />
        <div className="t-meta" style={{ marginBottom: 5 }}>{t('Condizioni di vendita (italiano)', 'Terms of sale (Italian)')}</div>
        <textarea className="dk-input" rows={4} disabled={ro} maxLength={5000} value={draft.terms_it}
          onChange={(e) => set({ terms_it: e.target.value })}
          placeholder={t('es. resi entro 14 giorni, tempi di spedizione…', 'e.g. returns within 14 days, shipping times…')} style={{ marginBottom: 12 }} />
        <div className="t-meta" style={{ marginBottom: 5 }}>{t('Condizioni di vendita (inglese)', 'Terms of sale (English)')}</div>
        <textarea className="dk-input" rows={4} disabled={ro} maxLength={5000} value={draft.terms_en}
          onChange={(e) => set({ terms_en: e.target.value })} />
      </div>

      {!ro && (
        <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
          <button className="dk-btn dk-btn--clay" aria-disabled={busy}
            onClick={() => save(settingsBody(draft), t('Impostazioni del negozio salvate', 'Shop settings saved'))}>
            <Icon name="check" size={15} color="#fff" />{t('Salva', 'Save')}
          </button>
        </div>
      )}
    </div>
  );
}
