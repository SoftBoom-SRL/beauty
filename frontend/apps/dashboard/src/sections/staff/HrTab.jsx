// HrTab — linguetta «HR» della scheda operatrice (solo con il permesso
// «team», come il costo orario): ferie, permessi, malattia e formazione
// dell'anno con lo storico, il monte annuo, i contratti col loro documento.
// Le assenze passate restano contate col turno di allora: dove oggi darebbe un
// altro conto lo storico lo dice, e si può ricontare (07-04, 22/12/2026).
// Ferie e permessi residui si contavano a mano sul calendario e i contratti
// stavano in un cassetto. Tutto facoltativo: senza monte non si mostrano
// residui, senza contratti la sezione dice solo che non ce ne sono.
// Un contratto o un monte in scrittura si dicono alla scheda (`onDraft`), che
// prima di andare altrove chiede e li salva con `saveRef`.
import { useCallback, useEffect, useRef, useState } from 'react';
import { amountText, cleanAmount, Icon, mediaUrl, numberField, toastApiError, todayStr } from '@youty/shared';
import { hrApi } from '../../api/staff.js';
import { sameValue } from '../../ui/rebase.js';
import { AVAIL_META, CONTRACT_KINDS, absenceHours, contractBody, countedThen, dayShort, eur, hrNum, inputCss, residualOf } from './lib.js';

const card = { padding: 16, boxShadow: 'none', border: '1px solid var(--hair)' };
const blankContract = () => ({ kind: 'permanent', start_date: todayStr(), end_date: '', weekly_hours: '', level: '', ccnl: '', gross_monthly_salary: '', note: '' });
const formOf = (c, lang) => ({
  id: c.id, kind: c.kind, start_date: c.start_date, end_date: c.end_date || '', weekly_hours: numberField(c.weekly_hours, lang),
  level: c.level || '', ccnl: c.ccnl || '', gross_monthly_salary: numberField(c.gross_monthly_salary, lang), note: c.note || '',
});
const NUMBERS = ['weekly_hours', 'gross_monthly_salary'];   // campi del contratto in cui si scrive un numero

/** Un modulo che si apre su un valore (`open`) e sa se ci si è scritto (`dirty`). */
function useForm() {
  const [form, setForm] = useState(null);
  const opened = useRef(null);
  const open = (v) => { opened.current = v; setForm(v); };
  return { form, setForm, open, dirty: !!form && !sameValue(form, opened.current) };
}

export default function HrTab({ operatorId, onDraft = null, saveRef = null, t, lang, fireToast }) {
  const [year, setYear] = useState(() => Number(todayStr().slice(0, 4)));
  const [summary, setSummary] = useState(null);
  const [contracts, setContracts] = useState(null);
  const { form: allowance, setForm: setAllowance, open: openAllowance, dirty: allowanceDirty } = useForm();   // { vacation_days, permit_hours }
  const { form: edit, setForm: setEdit, open: openContract, dirty: contractDirty } = useForm();               // il contratto aperto
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);
  const uploadFor = useRef(null);
  const toastErr = useCallback((err) => toastApiError(err, fireToast, t), [fireToast, t]);

  const loadSummary = useCallback(() => hrApi.summary(operatorId, { year }).then(setSummary), [operatorId, year]);
  const loadContracts = useCallback(() => hrApi.contracts(operatorId).then(setContracts), [operatorId]);
  useEffect(() => { setSummary(null); loadSummary().catch(toastErr); }, [loadSummary, toastErr]);
  useEffect(() => { loadContracts().catch(toastErr); }, [loadContracts, toastErr]);

  const saveAllowance = async () => {
    if (busy) return false;
    setBusy(true);
    try {
      await hrApi.setAllowance(operatorId, year, { vacation_days: amountText(allowance.vacation_days) || null, permit_hours: amountText(allowance.permit_hours) || null });
      setAllowance(null);
      fireToast({ msg: t('Monte salvato', 'Allowance saved'), icon: 'check' });
    } catch (err) { toastErr(err); setBusy(false); return false; }
    await loadSummary().catch(toastErr);
    setBusy(false);
    return true;
  };

  const recount = async (a, { then, now }) => {
    if (busy) return;
    if (!window.confirm(t(
      `Con i turni di oggi questa assenza conta ${now} invece di ${then}. Vuoi ricontarla così?`,
      `With today’s shifts this absence counts ${now} instead of ${then}. Count it that way?`,
    ))) return;
    setBusy(true);
    try {
      await hrApi.recount(operatorId, a.id);
      fireToast({ msg: t('Assenza ricontata', 'Absence counted again'), icon: 'check' });
      await loadSummary();
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };

  const saveContract = async () => {
    if (busy) return false;
    let body;
    try { body = contractBody(edit, t); } catch (err) { fireToast({ msg: err.message, icon: 'alert' }); return false; }
    setBusy(true);
    try {
      if (edit.id) await hrApi.updateContract(operatorId, edit.id, body);
      else await hrApi.createContract(operatorId, body);
      setEdit(null);
      fireToast({ msg: t('Contratto salvato', 'Contract saved'), icon: 'check' });
    } catch (err) { toastErr(err); setBusy(false); return false; }
    await loadContracts().catch(toastErr);
    setBusy(false);
    return true;
  };

  /* La scheda lo sa e, prima di portare via un contratto a metà, chiede. */
  const writing = allowanceDirty || contractDirty;
  useEffect(() => {
    onDraft?.(writing);
    return () => onDraft?.(false);
  }, [writing, onDraft]);
  if (saveRef) saveRef.current = async () => (!allowanceDirty || await saveAllowance()) && (!contractDirty || await saveContract());

  const removeContract = async (c) => {
    if (busy) return;
    if (!window.confirm(t('Eliminare questo contratto e il suo documento?', 'Delete this contract and its document?'))) return;
    setBusy(true);
    try {
      await hrApi.removeContract(operatorId, c.id);
      if (edit?.id === c.id) setEdit(null);
      await loadContracts();
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };

  const pickDocument = (c) => { uploadFor.current = c.id; fileRef.current?.click(); };
  const onFile = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || uploadFor.current == null) return;
    setBusy(true);
    try {
      await hrApi.uploadDocument(operatorId, uploadFor.current, file);
      fireToast({ msg: t('Documento caricato', 'Document uploaded'), icon: 'check' });
      await loadContracts();
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };
  // Il file si cancella dal disco e non si recupera: si chiede, col suo nome,
  // e il pulsante resta bloccato finché la richiesta non torna. «Togli» sta a
  // pochi pixel dal nome del documento, e sul tablet un tocco per aprirlo
  // cancellava il contratto firmato.
  const removeDocument = async (c) => {
    if (busy) return;
    const name = c.document_name || t('il documento', 'the document');
    if (!window.confirm(t(
      `Togliere «${name}» da questo contratto? Il file viene cancellato e non si può recuperare.`,
      `Remove “${name}” from this contract? The file is deleted and cannot be recovered.`,
    ))) return;
    setBusy(true);
    try { await hrApi.removeDocument(operatorId, c.id); await loadContracts(); } catch (err) { toastErr(err); } finally { setBusy(false); }
  };

  const kindLabel = (k) => { const row = CONTRACT_KINDS.find(([v]) => v === k); return row ? t(row[1], row[2]) : k; };
  const typeLabel = (k) => (AVAIL_META[k] || AVAIL_META.other)[lang === 'en' ? 'en' : 'it'];

  /* ---- riepilogo dell'anno ---- */
  const tiles = summary ? (() => {
    const vRes = residualOf(summary.vacation.residual_days);
    const pRes = residualOf(summary.permits.residual_hours);
    const training = summary.by_type.find((r) => r.type === 'training');
    return [
      { key: 'vacation', label: t('Ferie godute', 'Vacation taken'), value: hrNum(summary.vacation.used_days, lang) + ' ' + t('gg', 'd'),
        sub: vRes ? `${t('Residue', 'Left')}: ${hrNum(vRes.value, lang)} ${t('gg', 'd')}` : t('Monte non impostato', 'No allowance set'), over: vRes?.over },
      // Contano solo le assenze «Permesso»: le «Festività» (24 dicembre,
      // Ferragosto) non sono ore di permesso dell'operatrice.
      { key: 'permit', label: t('Permessi usati', 'Leave hours used'), value: hrNum(summary.permits.used_hours, lang) + ' h',
        sub: pRes ? `${t('Residui', 'Left')}: ${hrNum(pRes.value, lang)} h` : t('Monte non impostato', 'No allowance set'), over: pRes?.over,
        title: t('Contano le assenze di tipo «Permesso», a ore o a giornata. Le festività non scalano il monte.', 'Counts absences of type «Leave», by the hour or whole day. Holidays do not reduce the allowance.') },
      { key: 'sick', label: t('Malattia', 'Sick leave'), value: `${summary.sick.days} ${t('gg', 'd')}`,
        sub: `${summary.sick.episodes} ${summary.sick.episodes === 1 ? t('episodio', 'episode') : t('episodi', 'episodes')} · ${summary.sick.work_days} ${t('gg di turno', 'shift days')}` },
      { key: 'training', label: t('Formazione', 'Training'), value: `${training?.calendar_days || 0} ${t('gg', 'd')}`,
        sub: Number(training?.hours) ? `${hrNum(training.hours, lang)} h` : '' },
    ];
  })() : [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <input ref={fileRef} type="file" accept=".pdf,.doc,.docx,.jpg,.jpeg,.png" onChange={onFile} style={{ display: 'none' }} />

      {/* anno */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div className="t-meta" style={{ flex: 1 }}>{t('Ferie, permessi e assenze', 'Vacation, leave and absences')}</div>
        <button type="button" className="dk-iconbtn" onClick={() => setYear((y) => y - 1)} aria-label={t('Anno precedente', 'Previous year')}><Icon name="chevL" size={17} /></button>
        <span className="t-num" style={{ fontSize: 16, minWidth: 48, textAlign: 'center' }}>{year}</span>
        <button type="button" className="dk-iconbtn" onClick={() => setYear((y) => y + 1)} aria-label={t('Anno successivo', 'Next year')}><Icon name="chevR" size={17} /></button>
      </div>

      {!summary ? <div className="skel" style={{ height: 110, borderRadius: 16 }} /> : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 10 }}>
            {tiles.map((x) => (
              <div key={x.key} className="dk-card" data-hr-tile={x.key} style={card} title={x.title}>
                <div className="t-meta" style={{ fontSize: 9.5, marginBottom: 5, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ width: 7, height: 7, borderRadius: 99, background: (AVAIL_META[x.key] || AVAIL_META.other).c }} />{x.label}
                </div>
                <div className="t-num" style={{ fontSize: 20 }}>{x.value}</div>
                {x.sub && <div className="t-sm" style={{ marginTop: 3, color: x.over ? 'var(--danger)' : 'var(--muted)', fontWeight: x.over ? 700 : 500 }}>{x.sub}</div>}
              </div>
            ))}
          </div>
          {!summary.counted_on_shifts && (
            <div className="t-sm" style={{ color: 'var(--muted)' }}>
              {t('Senza turni impostati i giorni di ferie si contano sugli orari del centro, e le ore dei giorni interi non si conoscono.', 'Without shifts, vacation days are counted on the salon hours, and the hours of whole days are unknown.')}
            </div>
          )}

          {/* monte annuo */}
          <div className="dk-card" style={{ ...card, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div style={{ flex: 1, minWidth: 220 }}>
              <div style={{ fontWeight: 700, fontSize: 13.5 }}>{t('Monte annuo', 'Yearly allowance')}</div>
              <div className="t-sm" style={{ color: 'var(--muted)' }}>
                {summary.allowance.year == null
                  ? t('Non impostato: i residui non si calcolano.', 'Not set: no balances are computed.')
                  : `${hrNum(summary.allowance.vacation_days, lang)} ${t('gg di ferie', 'vacation days')} · ${hrNum(summary.allowance.permit_hours, lang)} ${t('h di permesso', 'leave hours')}`
                    + (summary.allowance.inherited ? ` (${t('impostato nel', 'set in')} ${summary.allowance.year})` : '')}
              </div>
            </div>
            {allowance ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <input value={allowance.vacation_days} onChange={(e) => setAllowance((a) => ({ ...a, vacation_days: cleanAmount(e.target.value, lang) }))} placeholder={t('gg ferie', 'vac. days')} aria-label={t('Giorni di ferie', 'Vacation days')} style={{ ...inputCss, width: 90, fontSize: 13.5, padding: '7px 9px' }} />
                <input value={allowance.permit_hours} onChange={(e) => setAllowance((a) => ({ ...a, permit_hours: cleanAmount(e.target.value, lang) }))} placeholder={t('h permesso', 'leave h')} aria-label={t('Ore di permesso', 'Leave hours')} style={{ ...inputCss, width: 90, fontSize: 13.5, padding: '7px 9px' }} />
                <button type="button" className="dk-btn dk-btn--ghost" onClick={() => setAllowance(null)} disabled={busy}>{t('Annulla', 'Cancel')}</button>
                <button type="button" className="dk-btn dk-btn--clay" onClick={saveAllowance} disabled={busy}>{t('Salva dal', 'Save from')} {year}</button>
              </div>
            ) : (
              <button type="button" className="dk-btn dk-btn--ghost" onClick={() => openAllowance({ vacation_days: numberField(summary.allowance.vacation_days, lang), permit_hours: numberField(summary.allowance.permit_hours, lang) })}>
                <Icon name="edit" size={14} />{summary.allowance.year == null ? t('Imposta', 'Set') : t('Modifica', 'Edit')}
              </button>
            )}
          </div>

          {/* storico dell'anno */}
          <div className="dk-card" style={card}>
            <div className="t-meta" style={{ marginBottom: 10 }}>{t('Storico', 'History')} · {year}</div>
            {!summary.history.length ? (
              <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessuna assenza in quest’anno.', 'No time off this year.')}</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {summary.history.map((a) => {
                  const counted = countedThen(a, t, lang);
                  return (
                  <div key={a.id} style={{ display: 'flex', alignItems: 'center', gap: 9, fontSize: 13 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 99, background: (AVAIL_META[a.type] || AVAIL_META.other).c, flexShrink: 0 }} />
                    <span style={{ fontWeight: 700, whiteSpace: 'nowrap' }}>{a.date_from === a.date_to ? dayShort(a.date_from, lang) : `${dayShort(a.date_from, lang)} – ${dayShort(a.date_to, lang)}`}</span>
                    <span style={{ flex: 1, minWidth: 0, color: 'var(--ink-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {typeLabel(a.type)}{absenceHours(a) ? ' · ' + absenceHours(a) : ''}{a.note ? ' · ' + a.note : ''}
                    </span>
                    {counted && (
                      <span className="t-sm" style={{ color: 'var(--muted)', whiteSpace: 'nowrap', flexShrink: 0 }}>
                        {counted.then} {t('col turno di allora', 'on the shifts of the time')}
                        <button type="button" data-recount={a.id} disabled={busy} onClick={() => recount(a, counted)} style={{ background: 'transparent', border: 'none', color: 'var(--clay-ink)', fontWeight: 700, cursor: 'pointer', fontSize: 12.5, padding: '0 0 0 8px' }}>{t('Riconta', 'Count again')}</button>
                      </span>
                    )}
                  </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}

      {/* contratti */}
      <div className="dk-card" style={card}>
        <div style={{ display: 'flex', alignItems: 'center', marginBottom: 10 }}>
          <div className="t-meta" style={{ flex: 1 }}>{t('Contratti', 'Contracts')}</div>
          {!edit && <button type="button" className="dk-btn dk-btn--ghost" onClick={() => openContract(blankContract())}><Icon name="plus" size={14} />{t('Nuovo contratto', 'New contract')}</button>}
        </div>
        {edit && (
          <div style={{ border: '1px solid var(--clay)', borderRadius: 12, padding: 12, marginBottom: 12 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8 }}>
              <label><div className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600, marginBottom: 3 }}>{t('Tipo', 'Type')}</div>
                <select value={edit.kind} onChange={(e) => setEdit((x) => ({ ...x, kind: e.target.value }))} style={{ ...inputCss, fontSize: 13.5, padding: '7px 9px' }}>
                  {CONTRACT_KINDS.map(([v, it, en]) => <option key={v} value={v}>{t(it, en)}</option>)}
                </select></label>
              {[['start_date', t('Dal', 'From'), 'date'], ['end_date', t('Al (vuoto = senza fine)', 'To (empty = open-ended)'), 'date'],
                ['weekly_hours', t('Ore settimanali', 'Weekly hours'), 'text'], ['level', t('Livello', 'Level'), 'text'],
                ['ccnl', 'CCNL', 'text'], ['gross_monthly_salary', t('Lordo mensile (€)', 'Gross monthly (€)'), 'text']].map(([f, label, type]) => (
                <label key={f}><div className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600, marginBottom: 3 }}>{label}</div>
                  <input type={type} value={edit[f]} onChange={(e) => { const v = NUMBERS.includes(f) ? cleanAmount(e.target.value, lang) : e.target.value; setEdit((x) => ({ ...x, [f]: v })); }} style={{ ...inputCss, fontSize: 13.5, padding: '7px 9px' }} /></label>
              ))}
            </div>
            <label style={{ display: 'block', marginTop: 8 }}><div className="t-sm" style={{ color: 'var(--muted)', fontWeight: 600, marginBottom: 3 }}>{t('Note', 'Notes')}</div>
              <textarea value={edit.note} onChange={(e) => setEdit((x) => ({ ...x, note: e.target.value }))} rows={2} style={{ ...inputCss, fontSize: 13.5, padding: '7px 9px', resize: 'vertical' }} /></label>
            <div style={{ display: 'flex', gap: 8, marginTop: 10, justifyContent: 'flex-end' }}>
              <button type="button" className="dk-btn dk-btn--ghost" onClick={() => setEdit(null)} disabled={busy}>{t('Annulla', 'Cancel')}</button>
              <button type="button" className="dk-btn dk-btn--clay" onClick={saveContract} disabled={busy}><Icon name="check" size={14} color="#fff" />{t('Salva', 'Save')}</button>
            </div>
          </div>
        )}
        {contracts == null ? <div className="skel" style={{ height: 60, borderRadius: 12 }} /> : !contracts.length ? (
          !edit && <div className="t-sm" style={{ color: 'var(--muted-2)' }}>{t('Nessun contratto registrato.', 'No contract recorded.')}</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {contracts.map((c) => (
              <div key={c.id} data-contract={c.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '10px 12px', borderRadius: 10, background: 'var(--paper-2)' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 700, fontSize: 13.5 }}>
                    {kindLabel(c.kind)} · {dayShort(c.start_date, lang)} – {c.end_date ? dayShort(c.end_date, lang) : t('in corso', 'ongoing')}
                  </div>
                  <div className="t-sm" style={{ color: 'var(--muted)' }}>
                    {[c.weekly_hours != null ? `${hrNum(c.weekly_hours, lang)} ${t('h/sett.', 'h/wk')}` : '', c.level, c.ccnl,
                      c.gross_monthly_salary != null ? `${eur(c.gross_monthly_salary, lang)} ${t('lordi/mese', 'gross/month')}` : ''].filter(Boolean).join(' · ')}
                  </div>
                  {c.note && <div className="t-sm" style={{ color: 'var(--ink-2)', marginTop: 3, whiteSpace: 'pre-wrap' }}>{c.note}</div>}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 6, fontSize: 12.5 }}>
                    {c.document_url ? (
                      <>
                        <a href={mediaUrl(c.document_url)} target="_blank" rel="noreferrer" style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--clay-ink)', fontWeight: 700 }}><Icon name="link" size={13} color="var(--clay-ink)" />{c.document_name || t('Documento', 'Document')}</a>
                        <button type="button" onClick={() => removeDocument(c)} disabled={busy} style={{ background: 'transparent', border: 'none', color: 'var(--muted)', cursor: busy ? 'default' : 'pointer', fontSize: 12 }}>{t('Togli', 'Remove')}</button>
                      </>
                    ) : (
                      <button type="button" onClick={() => pickDocument(c)} disabled={busy} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, background: 'transparent', border: 'none', color: 'var(--clay-ink)', fontWeight: 700, cursor: 'pointer', fontSize: 12.5, padding: 0 }}><Icon name="plus" size={13} color="var(--clay-ink)" />{t('Allega il documento', 'Attach the document')}</button>
                    )}
                  </div>
                </div>
                <button type="button" className="dk-iconbtn" disabled={contractDirty} onClick={() => openContract(formOf(c, lang))} aria-label={t('Modifica', 'Edit')}><Icon name="edit" size={15} /></button>
                <button type="button" className="dk-iconbtn" onClick={() => removeContract(c)} disabled={busy} aria-label={t('Elimina', 'Delete')}><Icon name="x" size={15} /></button>
              </div>
            ))}
          </div>
        )}
        <div className="t-sm" style={{ color: 'var(--muted-2)', marginTop: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
          <Icon name="lock" size={12} color="var(--muted-2)" />{t('Visibili solo al titolare e a chi ha il permesso «Team».', 'Visible only to the owner and to whoever holds the “Team” permission.')}
        </div>
      </div>
    </div>
  );
}
