// ErasureBox.jsx — «Cancella i dati personali» (07-03 della revisione del
// 22/12/2026). Una cliente che è già venuta non si elimina, perché le sue visite
// sono i conti del salone: a chi chiede di essere cancellata il titolare svuota
// la scheda. Tre pezzi: il riquadro in fondo a «Consensi» (ErasureCard), la
// finestra che prima dice che cosa va e che cosa resta (ErasureModal) e
// l'avviso sulla scheda già cancellata (ErasedBanner).
import { useEffect, useState } from 'react';
import { Icon, fmtDate, fmtEur } from '@youty/shared';
import DkConfirm from '../../ui/DkConfirm.jsx';
import { clientsApi } from '../../api/clients.js';
import { erasureBlocks, erasureKeeps, erasureToast } from './helpers.js';

export function ErasureCard({ onErase, t }) {
  return (
    <div className="dk-card" style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', padding: '14px 16px', marginTop: 22, boxShadow: 'none', border: '1px solid var(--hair)' }}>
      <div style={{ flex: '1 1 240px', minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: 14 }}>{t('La cliente chiede di essere cancellata', 'The client asks to be erased')}</div>
        <div className="t-sm" style={{ color: 'var(--muted-2)', fontSize: 11.5, marginTop: 2, lineHeight: 1.45 }}>
          {t('Se ne vanno nome, contatti, note, foto, moduli firmati e salute. Visite e incassi restano, senza nome.', 'Name, contacts, notes, photos, signed forms and health data go. Visits and takings stay, without a name.')}
        </div>
      </div>
      <button type="button" className="dk-btn dk-btn--ghost" onClick={onErase} style={{ height: 36, fontSize: 13, color: 'var(--danger)', borderColor: 'color-mix(in srgb, var(--danger) 35%, var(--hair))' }}>
        {t('Cancella i dati personali', 'Erase personal data')}
      </button>
    </div>
  );
}

/* `info` è la risposta di GET …/erasure (null mentre arriva). Finché c'è qualcosa
 * in sospeso con la cliente il server rifiuta: si dice che cosa, e «Cancella» resta spento. */
export function ErasureModal({ c, open, onClose, onErased, t, lang, fireToast, toastErr }) {
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return undefined;
    let dead = false;
    setInfo(null);
    clientsApi.erasure(c.id)
      .then((res) => { if (!dead) setInfo(res); })
      .catch((err) => { if (!dead) { toastErr(err); onClose(); } });
    return () => { dead = true; };
  }, [open, c.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const erase = async () => {
    setBusy(true);
    try {
      const res = await clientsApi.erase(c.id);
      onErased(res.client);
      fireToast(erasureToast(res, t));
      onClose();
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };

  const blocks = info ? erasureBlocks(info.blockers, t, (n) => fmtEur(n, lang)) : [];
  const line = { margin: '0 0 9px' };
  return (
    <DkConfirm open={open} onClose={onClose} onConfirm={erase} busy={busy} confirmDisabled={!info || blocks.length > 0}
      title={t('Cancellare i dati personali?', 'Erase personal data?')}
      confirmLabel={t('Cancella i dati', 'Erase data')} cancelLabel={t('Annulla', 'Cancel')}
      message={c.full_name}
      detail={!info ? <div className="skel" style={{ height: 120, borderRadius: 12 }} />
        : blocks.length ? (
          <div data-erasure-blocked="">
            <p style={line}>{t('Prima va chiuso quello che c’è ancora in sospeso con lei:', 'First close what is still open with her:')}</p>
            <ul style={{ margin: 0, paddingLeft: 18 }}>{blocks.map((b) => <li key={b} style={{ fontWeight: 600, color: 'var(--ink-2)' }}>{b}</li>)}</ul>
          </div>
        ) : (
          <div>
            <p style={line}>
              <b>{t('Si cancellano: ', 'Erased: ')}</b>
              {t('nome, numero, email e compleanno, note, foto e schede tecniche, moduli firmati, dichiarazione di salute e consensi, indirizzi degli ordini, carta salvata.', 'name, number, email and birthday, notes, photos and tech sheets, signed forms, health declaration and consents, order addresses, saved card.')}
            </p>
            <p style={line}><b>{t('Restano, senza nome: ', 'Kept, without a name: ')}</b>{erasureKeeps(info, t)}</p>
            {Number(info.credit) > 0 && (
              <p style={line}>{t(`Ha ancora ${fmtEur(info.credit, lang)} sulle sue carte: dopo si spendono solo con il codice, quindi daglielo prima.`, `She still has ${fmtEur(info.credit, lang)} on her cards: afterwards they can only be spent with the code, so give it to her first.`)}</p>
            )}
            <p style={line}>{t('I moduli firmati non si recuperano più: se ti servono come prova, salvane prima una copia.', 'Signed forms can’t be recovered: if you need them as proof, save a copy first.')}</p>
            {info.on_yourang && <p style={line}>{t('Il suo contatto su Yourang non si elimina da qui: va tolto da Yourang.', 'Her contact on Yourang can’t be deleted from here: remove it on Yourang.')}</p>}
            <p style={{ margin: 0, fontWeight: 700, color: 'var(--danger)' }}>{t('Non si può annullare.', 'This can’t be undone.')}</p>
          </div>
        )} />
  );
}

/** La scheda già cancellata: che cosa è rimasto, e la carta se Stripe non l'aveva ancora tolta. */
export function ErasedBanner({ c, canErase, onErased, t, lang, fireToast, toastErr }) {
  const [busy, setBusy] = useState(false);
  const retry = async () => {
    setBusy(true);
    try {
      const res = await clientsApi.erase(c.id);
      onErased(res.client);
      fireToast(erasureToast(res, t));
    } catch (err) { toastErr(err); } finally { setBusy(false); }
  };
  return (
    <div data-erased="" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '11px 14px', background: 'var(--paper-2)', border: '1px solid var(--hair)', borderRadius: 12, margin: '-6px 0 18px' }}>
      <Icon name="user" size={18} color="var(--muted)" />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--ink-2)' }}>
          {t(`Dati personali cancellati il ${fmtDate(c.erased_at, 'it', { weekday: false, year: true })}`, `Personal data erased on ${fmtDate(c.erased_at, 'en', { weekday: false, year: true })}`)}
        </div>
        <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 1 }}>
          {t('Restano le visite e gli incassi, senza nome. Se la cliente torna, crea una scheda nuova.', 'Visits and takings stay, without a name. If the client comes back, create a new profile.')}
        </div>
        {c.stripe_customer_id && (
          <div className="t-sm" style={{ color: 'var(--danger)', fontWeight: 600, marginTop: 3 }}>{t('La carta salvata non è stata ancora tolta da Stripe.', 'The saved card hasn’t been removed from Stripe yet.')}</div>
        )}
      </div>
      {c.stripe_customer_id && canErase && (
        <button type="button" className="dk-btn dk-btn--ghost" disabled={busy} style={{ height: 34, fontSize: 12.5, flexShrink: 0 }} onClick={retry}>{t('Riprova', 'Try again')}</button>
      )}
    </div>
  );
}
