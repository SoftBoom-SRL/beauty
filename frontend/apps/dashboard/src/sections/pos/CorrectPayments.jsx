// CorrectPayments.jsx — nel dettaglio di una vendita dello Storico, per il
// titolare: «Rettifica pagamenti» (POST /api/sales/{id}/correct-payments).
// Un conto battuto in contanti e pagato con la carta restava sbagliato per
// sempre nei totali per metodo, e l'unica strada era annullare l'incasso e
// rifarlo. Qui si cambia metodo o ripartizione a parità di totale, un giorno
// di cassa (e una sede) alla volta, con il motivo obbligatorio. Caparre, addebiti no-show
// e pagamenti con gift card non si toccano: il server dice perché
// (`correction_blocker`).
import { useMemo, useState } from 'react';
import { cleanAmount, Icon, numberField, toastApiError } from '@youty/shared';
import { salesApi } from '../../api/sales.js';
import { locationName } from '../../app/locationAccess.js';
import { amountField, inputCss, money, payMethods } from './lib.js';
import { centsToEur } from './money.js';
import {
  CORRECTABLE_METHODS, correctionBody, correctionError, correctionGap, correctionGroups, dayLabel, initialRows,
} from './corrections.js';

let rowSeq = 0;

export default function CorrectPayments({ sale, salon, onCorrected, fireToast, t, lang }) {
  const groups = useMemo(() => correctionGroups(sale.payments), [sale.payments]);
  const [open, setOpen] = useState(false);
  const [dayIdx, setDayIdx] = useState(0);
  const [rows, setRows] = useState([]);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);

  if (sale.correction_blocker) {
    return <div className="t-sm" style={{ color: 'var(--muted-2)', padding: '8px 0 0' }}>{t('Pagamenti non rettificabili:', 'Payments cannot be corrected:')} {sale.correction_blocker}</div>;
  }
  if (!groups.length) return null;

  const group = groups[Math.min(dayIdx, groups.length - 1)];
  const methods = payMethods(t).filter(([k]) => CORRECTABLE_METHODS.includes(k));
  const start = (idx) => {
    setDayIdx(idx);
    setRows(initialRows(groups[idx]));
    setOpen(true);
  };
  const setRow = (key, patch) => setRows((list) => list.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const addRow = () => {
    const used = new Set(rows.map((r) => r.method));
    const method = CORRECTABLE_METHODS.find((m) => !used.has(m)) || 'card';
    rowSeq += 1;
    setRows((list) => [...list, { key: 'n' + rowSeq, method, amount: '' }]);
  };
  const gap = correctionGap(rows, group);

  const save = async () => {
    if (busy) return;
    const err = correctionError(rows, group, reason, t);
    if (err) { fireToast({ msg: err, icon: 'alert' }); return; }
    setBusy(true);
    try {
      const res = await salesApi.correctPayments(sale.id, correctionBody(rows, group, reason));
      fireToast({ msg: t('Pagamenti rettificati', 'Payments corrected'), icon: 'check' });
      setOpen(false);
      setReason('');
      onCorrected(res);
    } catch (e) {
      toastApiError(e, fireToast, t);
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: '8px 0 0', flexWrap: 'wrap' }}>
        {groups.map((g, i) => (
          <button key={g.key} className="dk-btn dk-btn--ghost" style={{ height: 32, fontSize: 12.5 }} onClick={() => start(i)}>
            <Icon name="edit" size={14} />
            {groups.length > 1
              ? t(`Rettifica pagamenti del ${dayLabel(g.day)}`, `Correct payments of ${dayLabel(g.day)}`)
              : t('Rettifica pagamenti', 'Correct payments')}
            {locationName(salon, g.locationId) ? ' · ' + locationName(salon, g.locationId) : ''}
          </button>
        ))}
      </div>
    );
  }

  const blocked = !!correctionError(rows, group, reason, t);
  return (
    <div style={{ padding: '10px 12px', margin: '8px 0 0', borderRadius: 10, background: 'var(--surface-2)', border: '1px solid var(--hair)' }}>
      <div className="t-sm" style={{ fontWeight: 700, color: 'var(--ink)', marginBottom: 4 }}>
        {t('Rettifica pagamenti', 'Correct payments')}
        {groups.length > 1 && <span style={{ fontWeight: 600, color: 'var(--muted)' }}> · {dayLabel(group.day)}</span>}
      </div>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 10 }}>
        {t(`Cambia metodo o ripartizione: il totale resta ${money(centsToEur(group.cents), 'it')}, la cassa del giorno non cambia.`,
          `Change method or split: the total stays ${money(centsToEur(group.cents), 'en')}, the day’s register does not change.`)}
      </div>
      {rows.map((r) => (
        <div key={r.key} style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 8 }}>
          <select value={r.method} onChange={(e) => setRow(r.key, { method: e.target.value })} style={{ ...inputCss, cursor: 'pointer', minWidth: 130 }} aria-label={t('Metodo', 'Method')}>
            {methods.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <input value={amountField(r.amount, lang)} inputMode="decimal" onChange={(e) => setRow(r.key, { amount: cleanAmount(e.target.value, lang) })}
            placeholder={numberField('0.00', lang)} style={{ ...inputCss, width: 110 }} aria-label={t('Importo', 'Amount')} />
          {rows.length > 1 && (
            <button className="dk-iconbtn" style={{ width: 30, height: 30 }} onClick={() => setRows((list) => list.filter((x) => x.key !== r.key))} aria-label={t('Togli', 'Remove')}>
              <Icon name="x" size={14} />
            </button>
          )}
        </div>
      ))}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10, flexWrap: 'wrap' }}>
        {rows.length < CORRECTABLE_METHODS.length && (
          <button className="dk-btn dk-btn--ghost" style={{ height: 30, fontSize: 12.5 }} onClick={addRow}><Icon name="plus" size={13} />{t('Aggiungi metodo', 'Add method')}</button>
        )}
        <span className="t-sm" style={{ fontWeight: 700, color: gap === 0 ? 'var(--ok)' : 'var(--warn)' }}>
          {gap === 0 ? t('Totale giusto', 'Total matches')
            : gap > 0 ? t(`Mancano ${money(centsToEur(gap), 'it')}`, `${money(centsToEur(gap), 'en')} missing`)
              : t(`Avanzano ${money(centsToEur(-gap), 'it')}`, `${money(centsToEur(-gap), 'en')} too much`)}
        </span>
      </div>
      <input value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} style={{ ...inputCss, width: '100%', boxSizing: 'border-box' }}
        placeholder={t('Motivo (obbligatorio): es. battuto in contanti, pagato con la carta', 'Reason (required): e.g. rung up as cash, paid by card')} aria-label={t('Motivo', 'Reason')} />
      <div style={{ display: 'flex', gap: 8, marginTop: 10, justifyContent: 'flex-end' }}>
        <button className="dk-btn dk-btn--ghost" style={{ height: 32, fontSize: 12.5 }} disabled={busy} onClick={() => setOpen(false)}>{t('Indietro', 'Back')}</button>
        <button className="dk-btn dk-btn--clay" style={{ height: 32, fontSize: 12.5, opacity: blocked ? 0.6 : 1 }} aria-disabled={blocked || busy} onClick={save}>
          <Icon name="check" size={14} color="#fff" />{busy ? t('Registrazione…', 'Saving…') : t('Registra la rettifica', 'Save the correction')}
        </button>
      </div>
      <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 8 }}>
        {t('La rettifica resta nel registro con il motivo, chi l’ha fatta e quando.', 'The correction stays in the log with the reason, who made it and when.')}
      </div>
    </div>
  );
}
