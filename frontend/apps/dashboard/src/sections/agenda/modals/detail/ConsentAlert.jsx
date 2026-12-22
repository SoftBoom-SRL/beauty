// ConsentAlert — nel dettaglio della visita, sotto la cliente: i consensi
// informati dei suoi servizi non firmati (nella versione in uso) e le allergie
// o controindicazioni dichiarate. Solo un avviso: niente si blocca. Senza
// moduli configurati e senza dichiarazione non compare nulla. Con il permesso
// clienti, «Fai firmare» apre il modulo a schermo intero sul tablet.
import React, { useState } from 'react';
import { Icon, toastApiError } from '@youty/shared';
import { useDash } from '../../../../ctx.jsx';
import { useResource } from '../../../../hooks/useResource.js';
import * as agendaApi from '../../agendaApi.js';
import { signerOf, visitAlerts } from '../../../clienti/consents.js';
import SignModal from '../../../clienti/SignModal.jsx';

export default function ConsentAlert({ appt }) {
  const { t, lang, services, hasScope, fireToast } = useDash();
  const [tick, setTick] = useState(0);
  const [signing, setSigning] = useState(null);   // { documentId, documents, health, client }
  const clientId = appt?.client?.id;
  const { data: check } = useResource(() => agendaApi.getConsentCheck(appt.id), [appt.id, appt.updated_at, tick], {
    enabled: !!clientId,
    fallback: null,
  });
  const { consents, health } = visitAlerts(check, services, t, lang);

  const canSign = hasScope('clients');
  const startSigning = async (documentId) => {
    try {
      // La scheda completa per la lingua della cliente: quella della visita non
      // la porta, e il modulo le si apriva in italiano anche se legge l'inglese.
      // Senza scheda si firma lo stesso (in italiano, con il selettore della lingua).
      const [data, detail] = await Promise.all([
        agendaApi.getClientConsents(clientId),
        agendaApi.getClient(clientId).catch(() => null),
      ]);
      setSigning({ documentId, documents: data.documents, health: data.health, client: signerOf(appt.client, detail) });
    } catch (err) { toastApiError(err, fireToast, t); }
  };

  // Il foglio della firma sta fuori dall'avviso: dopo l'ultima firma non c'è più
  // niente da avvisare, e se la rilettura del controllo cade neppure. Stava
  // dentro e spariva con l'avviso, prima di «Grazie, modulo firmato» o mentre la
  // cliente stava ancora firmando (11-12 della revisione del 22/12/2026).
  return (
    <React.Fragment>
      {(consents.length > 0 || health.length > 0) && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 16 }}>
          {health.length > 0 && (
            <div style={{ display: 'flex', gap: 9, padding: '10px 13px', background: 'var(--danger-tint, var(--warn-tint))', border: '1px solid color-mix(in srgb, var(--danger) 30%, transparent)', borderRadius: 12 }}>
              <Icon name="alert" size={16} color="var(--danger)" style={{ flexShrink: 0, marginTop: 1 }} />
              <div style={{ fontSize: 13, lineHeight: 1.45, color: 'var(--ink-2)', minWidth: 0 }}>
                {health.map((a) => <div key={a.field}><b>{a.label}:</b> {a.text}</div>)}
              </div>
            </div>
          )}
          {consents.map((m) => (
            <div key={m.id} style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '10px 13px', background: 'var(--warn-tint)', borderRadius: 12 }}>
              <Icon name="edit" size={15} color="var(--warn)" style={{ flexShrink: 0 }} />
              <div style={{ flex: 1, minWidth: 0, fontSize: 13, lineHeight: 1.4, color: 'var(--ink-2)' }}>
                <div style={{ fontWeight: 700 }}>{m.text}</div>
                {m.services && <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Serve per', 'Needed for')}: {m.services}</div>}
              </div>
              {canSign && (
                <button className="dk-btn dk-btn--soft" style={{ height: 30, fontSize: 12.5, padding: '0 11px', flexShrink: 0 }} onClick={() => startSigning(m.id)}>{t('Fai firmare', 'Get it signed')}</button>
              )}
            </div>
          ))}
        </div>
      )}
      {signing && (
        <SignModal client={signing.client} documents={signing.documents} documentId={signing.documentId} health={signing.health}
          appointmentId={appt.id} onClose={() => setSigning(null)} onDone={() => setTick((n) => n + 1)} />
      )}
    </React.Fragment>
  );
}
