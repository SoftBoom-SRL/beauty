// NotesTab — «Note vendite»: le operatrici annotano a mano quanto hanno
// venduto («Michela: 20 €, poi 100 €») e la sezione somma da sola. Non è la
// cassa: queste note non entrano in cassa, report o magazzino.
import { useEffect, useState } from 'react';
import { cleanAmount, Icon, MONTHS_LONG_IT, MONTHS_LONG_EN, todayStr, toastApiError } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { inputCss, money } from './lib.js';
import { parseAmount, shiftMonth } from './notes.js';
import { salesApi } from '../../api/sales.js';
import { useLatestRequest } from '../../hooks/useLatestRequest.js';
import DateInput from '../../ui/DateInput.jsx';

export default function NotesTab() {
  const { t, lang, fireToast, hasScope, operators } = useDash();
  const [month, setMonth] = useState(todayStr().slice(0, 7));
  const [data, setData] = useState(null);
  const [opId, setOpId] = useState('');
  const [amount, setAmount] = useState('');
  const [label, setLabel] = useState('');
  const [day, setDay] = useState(todayStr());
  const [saving, setSaving] = useState(false);
  const req = useLatestRequest();

  const load = () => {
    const seq = req.begin();
    return salesApi.notes(month)
      .then((r) => { if (req.isLatest(seq)) setData(r); })
      .catch((err) => { if (req.isLatest(seq)) toastApiError(err, fireToast, t); });
  };
  useEffect(() => {
    if (!hasScope('sales')) return;
    setData(null);
    load();
  }, [month]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!hasScope('sales')) {
    return (
      <div className="dk-card" style={{ padding: '36px 24px', textAlign: 'center', maxWidth: 900 }}>
        <Icon name="alert" size={26} color="var(--muted-2)" />
        <div className="t-body" style={{ color: 'var(--muted)', marginTop: 10 }}>
          {t('Serve il permesso "vendite" per vedere le note di vendita.', 'The "sales" permission is required to view sales notes.')}
        </div>
      </div>
    );
  }

  const parsed = parseAmount(amount);
  const add = async (e) => {
    e.preventDefault();
    if (!parsed) { fireToast({ msg: t('Scrivi un importo maggiore di zero', 'Enter an amount above zero'), icon: 'alert' }); return; }
    setSaving(true);
    try {
      await salesApi.addNote({ operator_id: opId ? Number(opId) : null, amount: parsed, label, sold_on: day });
      setAmount(''); setLabel('');
      if (day.slice(0, 7) !== month) setMonth(day.slice(0, 7)); else await load();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setSaving(false);
    }
  };
  const remove = async (n) => {
    if (!window.confirm(t(`Eliminare la nota da ${money(n.amount, 'it')}?`, `Delete the ${money(n.amount, 'en')} note?`))) return;
    try { await salesApi.removeNote(n.id); await load(); } catch (err) { toastApiError(err, fireToast, t); }
  };

  const [y, m] = month.split('-').map(Number);
  const monthName = (lang === 'en' ? MONTHS_LONG_EN : MONTHS_LONG_IT)[m - 1] + ' ' + y;
  const ops = (operators || []).filter((o) => o.is_active !== false);

  return (
    <div style={{ maxWidth: 900 }}>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 14 }}>
        {t('Annota le vendite fatte: il totale si somma da solo. Sono promemoria, non entrano in cassa né nei report.', 'Jot down the sales made: the total adds up by itself. They are reminders and do not enter the register or reports.')}
      </div>

      <form onSubmit={add} className="dk-card" style={{ padding: 14, display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 16 }}>
        <select value={opId} onChange={(e) => setOpId(e.target.value)} style={inputCss} aria-label={t('Operatrice', 'Operator')}>
          <option value="">{t('Operatrice…', 'Operator…')}</option>
          {ops.map((o) => <option key={o.id} value={o.id}>{o.first_name} {o.last_name}</option>)}
        </select>
        <input value={amount} onChange={(e) => setAmount(cleanAmount(e.target.value, lang))} inputMode="decimal" placeholder={t('Importo €', 'Amount €')} style={{ ...inputCss, width: 110 }} aria-label={t('Importo', 'Amount')} />
        <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={200} placeholder={t('Nota (facoltativa)', 'Note (optional)')} style={{ ...inputCss, flex: 1, minWidth: 160 }} aria-label={t('Nota', 'Note')} />
        <DateInput value={day} max={todayStr()} onPick={setDay} style={inputCss} aria-label={t('Giorno', 'Day')} />
        <button type="submit" className="dk-btn dk-btn--clay" style={{ height: 36 }} disabled={saving || !parsed}><Icon name="plus" size={15} color="#fff" />{t('Aggiungi', 'Add')}</button>
      </form>

      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <button type="button" className="dk-iconbtn" style={{ width: 30, height: 30 }} onClick={() => setMonth(shiftMonth(month, -1))} aria-label={t('Mese precedente', 'Previous month')}><Icon name="chevL" size={15} /></button>
        <b style={{ minWidth: 150, textAlign: 'center' }}>{monthName}</b>
        <button type="button" className="dk-iconbtn" style={{ width: 30, height: 30 }} onClick={() => setMonth(shiftMonth(month, 1))} aria-label={t('Mese successivo', 'Next month')}><Icon name="chevR" size={15} /></button>
      </div>

      {!data ? <div className="skel" style={{ height: 92, borderRadius: 16 }} /> : (
        <>
          <div className="dk-card" style={{ padding: '14px 16px', marginBottom: 12 }}>
            <div className="t-meta">{t('Totale del mese', 'Month total')}</div>
            <div className="t-num" style={{ fontSize: 26, fontWeight: 800 }}>{money(data.total, lang)}</div>
            {data.by_operator.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 10 }}>
                {data.by_operator.map((r) => (
                  <span key={r.name} className="dk-pill" style={{ padding: '6px 12px', fontSize: 13, cursor: 'default' }}>
                    {r.name || t('Senza operatrice', 'No operator')} <b className="t-num">{money(r.total, lang)}</b> · {r.count}
                  </span>
                ))}
              </div>
            )}
          </div>
          {data.items.length === 0 ? (
            <div className="t-sm" style={{ color: 'var(--muted)', padding: 16 }}>{t('Nessuna nota in questo mese.', 'No notes this month.')}</div>
          ) : data.items.map((n) => (
            <div key={n.id} className="dk-card" style={{ padding: '10px 14px', display: 'flex', alignItems: 'center', gap: 12, marginBottom: 6 }}>
              <span className="t-sm" style={{ color: 'var(--muted)', width: 84 }}>{n.sold_on.split('-').reverse().join('/')}</span>
              <span style={{ flex: 1, minWidth: 0 }}>
                <b>{n.operator_name || t('Senza operatrice', 'No operator')}</b>
                {n.label && <span className="t-sm" style={{ color: 'var(--muted)' }}> · {n.label}</span>}
              </span>
              <b className="t-num">{money(n.amount, lang)}</b>
              <button type="button" className="dk-iconbtn" style={{ width: 28, height: 28 }} onClick={() => remove(n)} aria-label={t('Elimina', 'Delete')}><Icon name="x" size={14} /></button>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
