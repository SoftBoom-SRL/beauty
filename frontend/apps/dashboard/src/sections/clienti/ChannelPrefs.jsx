// ChannelPrefs.jsx — sotto i consensi della scheda: i canali del marketing
// (WhatsApp, email, SMS, telefono) e il registro dei consensi. Il consenso
// marketing della riga sopra resta il cancello: un canale spento restringe,
// e senza consenso nessun canale riceve promozioni. Senza preferenze scelte
// (tutte le clienti di oggi) i canali sono tutti accesi, come prima.
import { useState } from 'react';
import { Toggle, toastApiError } from '@youty/shared';
import { useDash, useLive } from '../../ctx.jsx';
import { useResource } from '../../hooks/useResource.js';
import { clientConsentsApi } from '../../api/consents.js';
import { dateTimeLabel } from './helpers.js';
import { CHANNELS, channelLabel, eventSentence, sourceLabel } from './consents.js';

export default function ChannelPrefs({ c, canWrite }) {
  const { t, lang, fireToast } = useDash();
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [showLog, setShowLog] = useState(false);
  const marketing = !!(c.consents || {}).marketing;
  const { data, setData } = useResource(() => clientConsentsApi.get(c.id), [c.id, marketing, tick], {
    onError: (err) => toastApiError(err, fireToast, t),
  });
  useLive(/^client\.consent_/, (events) => {
    if ((events || []).some((e) => e.payload?.client_id === c.id)) setTick((n) => n + 1);
  });
  if (!data) return null;

  const allowed = Object.fromEntries((data.preferences?.channels || []).map((ch) => [ch.channel, ch.allowed]));
  const setChannel = async (channel, value) => {
    if (busy) return;
    setBusy(true);
    try {
      const prefs = await clientConsentsApi.updatePreferences(c.id, { channels: { [channel]: value } });
      setData((d) => ({ ...d, preferences: prefs }));
      setTick((n) => n + 1);
      fireToast({
        msg: value ? t(`Marketing via ${channelLabel(channel, t)} attivato`, `Marketing via ${channelLabel(channel, t)} enabled`) : t(`Marketing via ${channelLabel(channel, t)} revocato`, `Marketing via ${channelLabel(channel, t)} revoked`),
        icon: value ? 'check' : 'x',
      });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setBusy(false); }
  };

  const events = data.events || [];
  return (
    <div style={{ marginTop: 18 }}>
      <div className="t-meta" style={{ marginBottom: 6 }}>{t('Canali del marketing', 'Marketing channels')}</div>
      <div className="t-sm" style={{ color: 'var(--muted)', marginBottom: 8, lineHeight: 1.45 }}>
        {marketing
          ? t('Un canale spento non riceve promozioni, anche con il consenso marketing attivo.', 'A channel turned off gets no promotions, even with marketing consent on.')
          : t('Consenso marketing non attivo: nessun canale riceve promozioni.', 'Marketing consent is off: no channel gets promotions.')}
      </div>
      <div className="dk-card" style={{ padding: 6, boxShadow: 'none', border: '1px solid var(--hair)', opacity: marketing ? 1 : 0.6 }}>
        {CHANNELS.map((ch, i) => (
          <div key={ch} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '11px 12px', borderTop: i ? '1px solid var(--hair)' : 'none' }}>
            <div style={{ flex: 1, fontWeight: 600, fontSize: 14 }}>{channelLabel(ch, t)}</div>
            <span className="t-sm" style={{ fontWeight: 700, color: marketing && allowed[ch] !== false ? 'var(--ok)' : 'var(--muted-2)' }}>
              {marketing && allowed[ch] !== false ? t('Attivo', 'On') : 'Off'}
            </span>
            {canWrite ? <Toggle on={allowed[ch] !== false} onChange={(v) => setChannel(ch, v)} label={channelLabel(ch, t)} /> : <span style={{ width: 8 }} />}
          </div>
        ))}
      </div>

      {events.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <button type="button" onClick={() => setShowLog((v) => !v)} className="t-sm" style={{ background: 'transparent', border: 'none', color: 'var(--clay-ink)', fontWeight: 700, cursor: 'pointer', padding: 0 }}>
            {showLog ? t('Nascondi il registro dei consensi', 'Hide the consent log') : t(`Registro dei consensi (${events.length})`, `Consent log (${events.length})`)}
          </button>
          {showLog && (
            <div style={{ marginTop: 8, borderLeft: '2px solid var(--hair)', paddingLeft: 12 }}>
              {events.map((e) => (
                <div key={e.id} className="t-sm" style={{ padding: '4px 0', color: 'var(--ink-2)', lineHeight: 1.4 }}>
                  <b>{eventSentence(e, t, lang)}</b>
                  <div style={{ color: 'var(--muted)', fontSize: 11.5 }}>
                    {dateTimeLabel(e.at, lang)} · {sourceLabel(e.source, t)}{e.actor_name ? ' · ' + e.actor_name : ''}{e.note && e.kind !== 'document' ? ' · ' + e.note : ''}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
