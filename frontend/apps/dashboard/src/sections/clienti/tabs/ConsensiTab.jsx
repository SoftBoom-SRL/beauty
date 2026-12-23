// ConsensiTab.jsx — GDPR consents (consents JSON: privacy / marketing /
// card_charge) + whatsapp_reminders, all persisted via PUT /api/clients/{id}.
// Sotto, con il permesso clienti, i canali del marketing e il registro dei
// consensi (ChannelPrefs, /api/consents); in fondo, solo per il titolare
// (`onErase`), la cancellazione dei dati personali.
import { Icon, Toggle } from '@youty/shared';
import { useDash } from '../../../ctx.jsx';
import { consentStamp, dateTimeLabel } from '../helpers.js';
import ChannelPrefs from '../ChannelPrefs.jsx';
import { ErasureCard } from '../ErasureBox.jsx';

/* Fuori dal componente: ricreata a ogni disegno, dopo un tocco l'interruttore veniva
 * rifatto da capo e perdeva il fuoco (come Cons in NewClientModal). */
function Row({ label, sub, stamp, on, onChange, first, canWrite, t }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '15px 14px', borderTop: first ? 'none' : '1px solid var(--hair)' }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: 14 }}>{label}</div>
        {sub && <div className="t-sm" style={{ color: 'var(--muted-2)', fontSize: 11.5 }}>{sub}</div>}
        {stamp && <div className="t-sm" style={{ color: 'var(--muted)', fontSize: 11.5, marginTop: 2 }}>{stamp}</div>}
      </div>
      <span className="t-sm" style={{ fontWeight: 700, color: on ? 'var(--ok)' : 'var(--muted-2)' }}>{on ? t('Attivo', 'On') : 'Off'}</span>
      {canWrite ? <Toggle on={!!on} onChange={onChange} label={label} /> : <span style={{ width: 8 }} />}
    </div>
  );
}

export default function ConsensiTab({ c, updateClient, canWrite, onErase }) {
  const { t, lang, hasScope } = useDash();
  const consents = c.consents || {};

  // Solo il flag toccato (C15): il server lo fonde con quelli salvati e ne
  // scrive la data. Rimandare l'intero dizionario letto all'apertura ridava il
  // marketing a chi l'aveva appena revocato dall'app (14-05); e due caselle
  // spuntate di seguito non si annullano più, perché ognuna manda solo sé.
  const setConsent = (key, v) => updateClient(
    { consents: { [key]: v } },
    { msg: v ? t('Consenso attivato', 'Consent enabled') : t('Consenso revocato', 'Consent revoked'), icon: v ? 'check' : 'x' },
  );
  // la data che il server ha registrato, se c'è: niente data, niente promessa
  const stampOf = (key) => {
    const s = consentStamp(consents, key);
    if (!s) return null;
    const when = dateTimeLabel(s.at, lang);
    return s.kind === 'given' ? t(`Concesso il ${when}`, `Given on ${when}`) : t(`Revocato il ${when}`, `Revoked on ${when}`);
  };
  const setWa = (v) => updateClient(
    { whatsapp_reminders: v },
    { msg: v ? t('Promemoria WhatsApp attivati', 'WhatsApp reminders enabled') : t('Promemoria WhatsApp disattivati', 'WhatsApp reminders disabled'), icon: 'whatsapp' },
  );

  const row = { t, canWrite };
  return (
    <div style={{ maxWidth: 520 }}>
      <div className="dk-card" style={{ padding: 8, boxShadow: 'none', border: '1px solid var(--hair)' }}>
        <Row {...row} first
          label={t('Autorizzazione addebito carta', 'Card charge authorization')}
          sub={t('Addebito no-show e cancellazioni tardive', 'No-show & late-cancel charge')}
          stamp={stampOf('card_charge')}
          on={consents.card_charge}
          onChange={(v) => setConsent('card_charge', v)} />
        <Row {...row}
          label={t('Privacy & trattamento dati', 'Privacy & data')}
          sub={t("Obbligatorio per l'anagrafica", 'Required for records')}
          stamp={stampOf('privacy')}
          on={consents.privacy}
          onChange={(v) => setConsent('privacy', v)} />
        <Row {...row}
          label={t('Comunicazioni marketing', 'Marketing messages')}
          sub={t('Promozioni e novità', 'Promotions and news')}
          stamp={stampOf('marketing')}
          on={consents.marketing}
          onChange={(v) => setConsent('marketing', v)} />
        <Row {...row}
          label={t('Promemoria WhatsApp', 'WhatsApp reminders')}
          sub={t('Conferme e promemoria appuntamenti', 'Appointment confirmations and reminders')}
          on={c.whatsapp_reminders}
          onChange={setWa} />
      </div>

      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8, marginTop: 12, padding: '10px 14px', background: 'var(--surface-2)', borderRadius: 12 }}>
        <Icon name="edit" size={14} color="var(--muted)" />
        <span className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.45 }}>
          {t('Modificabili a mano: i consensi possono arrivare anche da modulo cartaceo firmato in salone.', 'Editable by hand: consents may also come from a paper form signed in the salon.')}
        </span>
      </div>

      {hasScope('clients') && <ChannelPrefs c={c} canWrite={canWrite} />}
      {onErase && <ErasureCard onErase={onErase} t={t} />}
    </div>
  );
}
