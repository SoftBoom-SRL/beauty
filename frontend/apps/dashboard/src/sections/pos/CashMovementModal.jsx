// CashMovementModal.jsx — «Movimento di cassa» del titolare, dalla Cassa del
// giorno (POST /api/sales/cash-movements). Un fondo cassa mancante, una spesa
// pagata con i contanti del cassetto o un incasso registrato altrove non
// avevano un posto, e la cassa non tornava con il cassetto. Il movimento entra
// nella cassa del giorno scelto come «Rettifiche», mai nel venduto; non si
// modifica né si cancella (uno sbagliato si compensa con uno opposto).
import React, { useState } from 'react';
import { cleanAmount, Icon, numberField, todayStr, toastApiError } from '@youty/shared';
import { DkModal, DkSeg } from '../../ui/index.js';
import { salesApi } from '../../api/sales.js';
import { inputCss, payMethods } from './lib.js';
import { CORRECTABLE_METHODS, dayLabel, movementBody, movementError } from './corrections.js';

export default function CashMovementModal({ day, locations, defaultLocationId, onClose, onDone, fireToast, t, lang }) {
  const [direction, setDirection] = useState('in');
  const [amount, setAmount] = useState('');
  const [method, setMethod] = useState('cash');
  const [reason, setReason] = useState('');
  const [locationId, setLocationId] = useState(defaultLocationId || '');
  const [busy, setBusy] = useState(false);
  const methods = payMethods(t).filter(([k]) => CORRECTABLE_METHODS.includes(k));
  const fields = { amount, method, reason, day, today: todayStr() };
  const blocked = !!movementError(fields, t);

  const save = async () => {
    if (busy) return;
    const err = movementError(fields, t);
    if (err) { fireToast({ msg: err, icon: 'alert' }); return; }
    setBusy(true);
    try {
      await salesApi.cashMovement(movementBody({ amount, direction, method, reason, day, locationId: locationId ? Number(locationId) : null }));
      fireToast({ msg: t('Movimento di cassa registrato', 'Cash movement recorded'), icon: 'check' });
      onDone();
      onClose();
    } catch (e) {
      toastApiError(e, fireToast, t);
    } finally {
      setBusy(false);
    }
  };

  return (
    <DkModal open onClose={onClose} title={t('Movimento di cassa', 'Cash movement')} sub={t(`Cassa del ${dayLabel(day)}`, `Register of ${dayLabel(day)}`)} width={460}
      foot={<React.Fragment>
        <button className="dk-btn dk-btn--ghost" onClick={onClose}>{t('Annulla', 'Cancel')}</button>
        <button className="dk-btn dk-btn--clay" aria-disabled={blocked || busy} style={{ opacity: blocked ? 0.6 : 1 }} onClick={save}>
          <Icon name="check" size={16} color="#fff" />{busy ? t('Registrazione…', 'Saving…') : t('Registra', 'Record')}
        </button>
      </React.Fragment>}>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 14 }}>
        {t('Denaro entrato o uscito fuori da una vendita: entra nella cassa del giorno come «Rettifiche», non nel venduto. Non si modifica: uno sbagliato si compensa con uno opposto.',
          'Money in or out outside a sale: it goes into the day’s register as «Adjustments», not into sales. It cannot be edited: a wrong one is offset by an opposite one.')}
      </div>
      <DkSeg value={direction} onChange={setDirection} style={{ marginBottom: 14 }}
        options={[{ value: 'in', label: t('Entrata', 'Money in') }, { value: 'out', label: t('Uscita', 'Money out') }]} />
      <div style={{ display: 'flex', gap: 10, marginBottom: 12 }}>
        <input value={amount} inputMode="decimal" autoFocus onChange={(e) => setAmount(cleanAmount(e.target.value, lang))}
          placeholder={numberField('0.00', lang)} style={{ ...inputCss, width: 130 }} aria-label={t('Importo', 'Amount')} />
        <select value={method} onChange={(e) => setMethod(e.target.value)} style={{ ...inputCss, cursor: 'pointer', flex: 1 }} aria-label={t('Metodo', 'Method')}>
          {methods.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </div>
      {/* la sede solo se il salone ne ha più d'una: con una sola non c'è niente da scegliere */}
      {(locations || []).length > 1 && (
        <select value={locationId} onChange={(e) => setLocationId(e.target.value)} style={{ ...inputCss, cursor: 'pointer', width: '100%', marginBottom: 12 }} aria-label={t('Sede', 'Location')}>
          <option value="">{t('Nessuna sede', 'No location')}</option>
          {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
      )}
      <input value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} style={{ ...inputCss, width: '100%', boxSizing: 'border-box' }}
        placeholder={t('Motivo (obbligatorio): es. fondo cassa, spesa caffè', 'Reason (required): e.g. cash float, coffee expense')} aria-label={t('Motivo', 'Reason')} />
    </DkModal>
  );
}
