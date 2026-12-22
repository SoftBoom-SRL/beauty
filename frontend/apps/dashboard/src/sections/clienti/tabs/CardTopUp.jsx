// CardTopUp.jsx — nella finestra della carta (WalletTab): la ricarica del
// credito prepagato («carta VIP») con importo, metodo, scontrino e il bonus.
// Lo stato sta qui e non nel portafoglio: così chiudendo la finestra se ne va,
// mentre prima i 50 € scritti per una carta restavano pronti in quella aperta
// dopo (nota dell'area 11, revisione del 22/12/2026).
import { useState } from 'react';
import { cleanAmount, Icon, numberField, fmtEurNoFree, toastApiError } from '@youty/shared';
import { useDash } from '../../../ctx.jsx';
import { giftCardsApi } from '../../../api/marketing.js';
import { posLocationParams } from '../../../app/locationAccess.js';
import { vipBonusCents } from '../../fedelta/vipBonus.js';
import { centsToApi, payMethods, toCents } from '../../pos/lib.js';
import ReceiptToggle from '../../pos/ReceiptToggle.jsx';

/** `onDone(card)`: la carta com'è dopo la ricarica. */
export default function CardTopUp({ card, onDone }) {
  const { t, lang, fireToast, settings, salon, locationId } = useDash();
  const [form, setForm] = useState({ amt: '', method: 'card', receipt: true, busy: false });
  const put = (patch) => setForm((f) => ({ ...f, ...patch }));
  const bonus = vipBonusCents(settings?.gift_card_bonus_rules, form.amt) / 100;

  const topUp = async () => {
    const cents = toCents(form.amt);
    if (!(cents > 0)) { fireToast({ msg: t('Indica quanto ricaricare', 'Enter the top-up amount'), icon: 'alert' }); return; }
    put({ busy: true });
    try {
      const updated = await giftCardsApi.topUp(card.id, {
        amount: centsToApi(cents), method: form.method, receipt_issued: form.receipt, ...posLocationParams(salon, locationId),
      });
      fireToast({ msg: t(`Ricaricata: saldo ${fmtEurNoFree(updated.balance, 'it')}`, `Topped up: balance ${fmtEurNoFree(updated.balance, 'en')}`), icon: 'check' });
      put({ amt: '', receipt: true, busy: false });
      onDone(updated);
    } catch (err) {
      toastApiError(err, fireToast, t);
      put({ busy: false });
    }
  };

  return (
    <div data-top-up style={{ borderTop: '1px solid var(--hair)', paddingTop: 14, marginTop: 4 }}>
      <div className="t-meta" style={{ marginBottom: 8 }}>{t('Ricarica', 'Top up')}</div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, border: '1px solid var(--hair)', borderRadius: 9, padding: '7px 9px', background: 'var(--surface)' }}>
          <span style={{ color: 'var(--muted-2)', fontWeight: 700 }}>€</span>
          <input type="text" inputMode="decimal" value={form.amt} placeholder={numberField('0.00', lang)} aria-label={t('Importo della ricarica', 'Top-up amount')}
            onChange={(e) => put({ amt: cleanAmount(e.target.value, lang) })}
            style={{ border: 'none', outline: 'none', background: 'transparent', fontFamily: 'ui-monospace, monospace', fontWeight: 700, fontSize: 13.5, width: 70 }} />
        </div>
        {payMethods(t).filter(([k]) => k !== 'gift_card').map(([k, l]) => (
          <button key={k} type="button" className="dk-pill" aria-pressed={form.method === k} onClick={() => put({ method: k })}
            style={{ padding: '6px 11px', fontSize: 12.5, fontWeight: 700, background: form.method === k ? 'var(--info)' : undefined, borderColor: form.method === k ? 'var(--info)' : undefined, color: form.method === k ? '#fff' : undefined }}>{l}</button>
        ))}
      </div>
      {/* il bonus della carta VIP (Impostazioni), detto prima di ricaricare */}
      {bonus > 0 && (
        <div data-vip-bonus="" className="t-sm" style={{ marginTop: 8, color: 'var(--ok)', fontWeight: 700 }}>
          {t(`+ bonus ${fmtEurNoFree(bonus, 'it')} di credito (in cassa solo il pagato)`, `+ ${fmtEurNoFree(bonus, 'en')} bonus credit (only what is paid goes in the register)`)}
        </div>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 10 }}>
        <div style={{ flex: 1 }}><ReceiptToggle value={form.receipt} onChange={(receipt) => put({ receipt })} t={t} /></div>
        <button className="dk-btn dk-btn--clay" disabled={form.busy} onClick={topUp}>
          <Icon name="plus" size={16} color="#fff" />{t('Ricarica', 'Top up')}
        </button>
      </div>
    </div>
  );
}
