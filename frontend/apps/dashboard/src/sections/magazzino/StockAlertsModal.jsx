// StockAlertsModal.jsx — «Avvisi» del magazzino, solo per il titolare
// (GET/PUT /api/inventory/alert-settings). Quando un prodotto scende alla sua
// scorta minima l'avviso arriva sempre nella campanella di chi ha il magazzino
// e a Yourang (per le automazioni WhatsApp); qui si accende anche l'email, che
// di serie è spenta, e si sceglie a chi mandarla (vuoto = i titolari).
import React, { useEffect, useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import { DkModal } from '../../ui/index.js';
import { productsApi } from '../../api/inventory.js';
import { parseRecipients, recipientsError } from './alerts.js';

export default function StockAlertsModal({ onClose, fireToast, t }) {
  const [data, setData] = useState(null);
  const [enabled, setEnabled] = useState(false);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    productsApi.alertSettings()
      .then((r) => {
        if (!alive) return;
        setData(r);
        setEnabled(!!r.email_enabled);
        setText((r.recipients || []).join(', '));
      })
      .catch((err) => { if (alive) { toastApiError(err, fireToast, t); onClose(); } });
    return () => { alive = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const recipients = parseRecipients(text);
  const error = recipientsError(recipients, t);

  const save = async () => {
    if (busy || !data) return;
    if (error) { fireToast({ msg: error, icon: 'alert' }); return; }
    setBusy(true);
    try {
      await productsApi.saveAlertSettings({ email_enabled: enabled, recipients });
      fireToast({ msg: enabled ? t('Avvisi per email attivi', 'Email alerts on') : t('Avvisi per email spenti', 'Email alerts off'), icon: 'check' });
      onClose();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setBusy(false);
    }
  };

  const owners = (data?.owner_emails || []).join(', ');
  return (
    <DkModal open onClose={onClose} title={t('Avvisi di sotto scorta', 'Low-stock alerts')} width={480}
      sub={t('Quando un prodotto scende alla sua scorta minima.', 'When a product drops to its minimum stock.')}
      foot={<React.Fragment>
        <button className="dk-btn dk-btn--ghost" onClick={onClose}>{t('Annulla', 'Cancel')}</button>
        <button className="dk-btn dk-btn--clay" aria-disabled={!data || !!error || busy} style={{ opacity: !data || error ? 0.6 : 1 }} onClick={save}>
          <Icon name="check" size={16} color="#fff" />{busy ? t('Salvataggio…', 'Saving…') : t('Salva', 'Save')}
        </button>
      </React.Fragment>}>
      {!data ? (
        <div className="skel" style={{ height: 120, borderRadius: 12 }} />
      ) : (
        <React.Fragment>
          <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 14 }}>
            {t('L’avviso arriva sempre nella campanella di chi ha il magazzino e a Yourang, per le automazioni su WhatsApp. Un avviso per discesa: il prossimo arriva dopo che la giacenza è tornata sopra la soglia. I prodotti con scorta minima 0 non avvisano.',
              'The alert always reaches the bell of whoever manages inventory, and Yourang for WhatsApp automations. One alert per drop: the next one comes after stock has gone back above the threshold. Products with minimum stock 0 never alert.')}
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', marginBottom: 14 }}>
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
            <span style={{ fontWeight: 700, fontSize: 14 }}>{t('Manda anche un’email', 'Also send an email')}</span>
          </label>
          <div className="t-meta" style={{ marginBottom: 6 }}>{t('Destinatari', 'Recipients')}</div>
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} disabled={!enabled}
            placeholder={owners ? t(`Vuoto = i titolari (${owners})`, `Empty = the owners (${owners})`) : t('Indirizzi email, separati da virgole', 'Email addresses, comma separated')}
            style={{ width: '100%', boxSizing: 'border-box', border: '1px solid var(--hair)', borderRadius: 9, padding: '8px 11px', fontSize: 13, fontFamily: 'var(--sans)', background: enabled ? 'var(--surface)' : 'var(--surface-2)', color: 'var(--ink)', resize: 'vertical' }} />
          {enabled && error && <div className="t-sm" style={{ color: 'var(--danger)', marginTop: 6 }}>{error}</div>}
          {!data.email_available && (
            <div className="t-sm" style={{ display: 'flex', gap: 7, alignItems: 'center', color: 'var(--warn)', fontWeight: 600, marginTop: 12 }}>
              <Icon name="alert" size={14} color="var(--warn)" />
              {t('Il servizio email non è configurato sul server: finché non lo è, le email non partono.', 'The email service is not configured on the server: until it is, emails are not sent.')}
            </div>
          )}
        </React.Fragment>
      )}
    </DkModal>
  );
}
