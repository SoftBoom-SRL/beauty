// TreatwellDrawer.jsx — «Collegamento Treatwell» (backend: apps/treatwell).
// Il plugin Chrome del computer della reception tiene allineata l'agenda con
// Treatwell Pro: porta qui gli appuntamenti presi là, e scrive là quelli presi
// qui (assistente vocale, app, dashboard). Da qui si collega il plugin, si
// abbinano operatrici e servizi, si accendono le scritture e si vede la coda.
import { useEffect, useRef, useState } from 'react';
import { API_URL, Icon, Toggle, fmtDateIt, fmtTime, toastApiError } from '@youty/shared';
import DkDrawer from '../../ui/DkDrawer.jsx';
import DrawerHead from '../../ui/DrawerHead.jsx';
import DkConfirm from '../../ui/DkConfirm.jsx';
import DkDrop from '../../ui/DkDrop.jsx';
import { useDash } from '../../ctx.jsx';
import { treatwellApi } from '../../api/integrations.js';
import { TONE_COLOR, linkState, mappingChanges, opLabel, sendCodeToPlugin, stateText, unmappedCount } from './treatwell.js';

const when = (x) => fmtDateIt(x, { weekday: false }) + ' ' + fmtTime(x);

function Section({ title, children }) {
  return (
    <div style={{ marginTop: 22 }}>
      <div className="t-sm" style={{ fontWeight: 700, textTransform: 'uppercase', letterSpacing: '.04em', color: 'var(--muted)', marginBottom: 8 }}>{title}</div>
      {children}
    </div>
  );
}

export default function TreatwellDrawer({ onClose, onChange }) {
  const { t, fireToast } = useDash();
  const [status, setStatus] = useState(null);
  const [code, setCode] = useState(null);        // { code, expires_at } se il plugin non l'ha preso da solo
  const [mapping, setMapping] = useState(null);
  const [draft, setDraft] = useState(null);
  const [ops, setOps] = useState([]);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(null);   // 'disconnect' | 'import'

  // La riga in Impostazioni mostra lo stesso stato: le si passa ogni lettura.
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const load = () => treatwellApi.status().then((s) => { setStatus(s); onChangeRef.current?.(s); return s; }).catch(() => setStatus(null));
  const loadOps = () => treatwellApi.ops().then(setOps).catch(() => setOps([]));
  const loadMapping = () => treatwellApi.mapping().then((m) => { setMapping(m); setDraft(m); }).catch(() => setMapping(null));
  const loaders = useRef(null);
  loaders.current = { load, loadOps, loadMapping, hasMapping: () => !!mapping };

  useEffect(() => {
    const l = () => loaders.current;
    l().load().then((s) => { if (s?.paired) { l().loadOps(); l().loadMapping(); } });
    // Lo stato del plugin cambia da solo (computer acceso o spento, login):
    // finché il pannello è aperto lo si rilegge dal portale ogni 10 secondi.
    // Il plugin può collegarsi mentre il pannello è aperto: l'abbinamento si
    // carica appena il collegamento c'è, non solo all'apertura.
    const timer = setInterval(() => {
      l().load().then((s) => { if (s?.paired && !l().hasMapping()) l().loadMapping(); });
      l().loadOps();
    }, 10000);
    return () => clearInterval(timer);
  }, []);

  const act = async (fn, okMsg) => {
    setBusy(true);
    try {
      await fn();
      if (okMsg) fireToast({ msg: okMsg, icon: 'check' });
    } catch (err) { toastApiError(err, fireToast, t); }
    finally { setBusy(false); }
  };

  const pair = () => act(async () => {
    const fresh = await treatwellApi.pairing();
    const taken = await sendCodeToPlugin(fresh.code, API_URL);
    if (taken) {
      setCode(null);
      fireToast({ msg: t('Plugin collegato a questo salone', 'Plugin connected to this salon'), icon: 'check' });
      setTimeout(() => { load().then((s) => { if (s?.paired) { loadOps(); loadMapping(); } }); }, 1500);
    } else {
      setCode(fresh);
    }
  });

  const saveMapping = () => act(async () => {
    const m = await treatwellApi.saveMapping(mappingChanges(mapping, draft));
    setMapping(m);
    setDraft(m);
    loadOps();
  }, t('Abbinamento salvato', 'Mapping saved'));

  const setRow = (rows, key, treatwellId, value) => setDraft((d) => ({
    ...d, [rows]: d[rows].map((r) => (r.treatwell_id === treatwellId ? { ...r, [key]: value } : r)),
  }));

  const state = linkState(status);
  const info = stateText(status, t, when);
  const changes = mappingChanges(mapping, draft);
  const dirty = changes.staff.length + changes.services.length > 0;
  const missing = unmappedCount(draft);
  const opNone = { value: null, label: t('— non abbinata —', '— not mapped —') };
  const svcNone = { value: null, label: t('— non abbinato —', '— not mapped —') };

  return (
    <DkDrawer open onClose={onClose}>
      <DrawerHead onClose={onClose} title={t('Collegamento Treatwell', 'Treatwell link')}
        sub={t('Agenda allineata con Treatwell Pro, in tempo reale', 'Calendar kept in sync with Treatwell Pro, in real time')} />

      <div className="scroll" style={{ flex: 1, overflowY: 'auto', padding: '18px 22px 30px' }}>
        <div className="dk-card" style={{ padding: 14, display: 'flex', gap: 12, alignItems: 'flex-start' }}>
          <span style={{ width: 10, height: 10, borderRadius: 99, marginTop: 5, background: TONE_COLOR[info.tone], flexShrink: 0 }} />
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 15 }}>{info.title}</div>
            {info.sub && <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginTop: 3 }}>{info.sub}</div>}
            {status?.last_error && state !== 'unpaired' && (
              <div className="t-sm" style={{ color: 'var(--danger)', lineHeight: 1.5, marginTop: 6 }}>{status.last_error}</div>
            )}
          </div>
        </div>

        {state === 'unpaired' && (
          <Section title={t('Collega il computer della reception', 'Connect the front-desk computer')}>
            <ol className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.7, paddingLeft: 18, margin: '0 0 12px' }}>
              <li>{t('Su quel computer apri questa pagina in Chrome.', 'On that computer open this page in Chrome.')}</li>
              <li>{t('Installa il plugin «YouRang per Treatwell».', 'Install the “YouRang for Treatwell” plugin.')}</li>
              <li>{t('Premi «Collega questo computer»: il plugin si collega da solo.', 'Press “Connect this computer”: the plugin connects by itself.')}</li>
            </ol>
            <button className="dk-btn dk-btn--clay" style={{ width: '100%' }} disabled={busy} onClick={pair}>
              <Icon name="link" size={16} color="#fff" />{t('Collega questo computer', 'Connect this computer')}
            </button>
            {code && (
              <div className="dk-card" style={{ marginTop: 12, padding: 14, textAlign: 'center' }}>
                <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Il plugin non è in questo Chrome: aprilo sul computer della reception e scrivi questo codice', 'The plugin is not in this Chrome: open it on the front-desk computer and type this code')}</div>
                <div style={{ fontSize: 34, fontWeight: 800, letterSpacing: '.18em', margin: '8px 0' }}>{code.code}</div>
                <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Vale fino alle ', 'Valid until ') + fmtTime(code.expires_at)}</div>
              </div>
            )}
          </Section>
        )}

        {status?.paired && (
          <>
            <Section title={t('Scritture su Treatwell', 'Writes to Treatwell')}>
              <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
                <span style={{ opacity: busy ? 0.55 : 1, pointerEvents: busy ? 'none' : 'auto', marginTop: 2 }}>
                  <Toggle on={!!status.writes_enabled} onChange={(on) => act(async () => setStatus(await treatwellApi.setWrites(on)))} />
                </span>
                <span className="t-sm" style={{ lineHeight: 1.5 }}>
                  <b>{t('Scrivi su Treatwell le prenotazioni prese qui', 'Write bookings made here to Treatwell')}</b><br />
                  <span style={{ color: 'var(--muted)' }}>{t('Assistente vocale, app e dashboard: prenotazioni, spostamenti e disdette arrivano su Treatwell in pochi secondi. Accendila dopo aver controllato l’abbinamento qui sotto.', 'Voice assistant, app and dashboard: bookings, moves and cancellations reach Treatwell within seconds. Turn it on after checking the mapping below.')}</span>
                </span>
              </div>
              {status.ops && (status.ops.pending + status.ops.blocked + status.ops.failed > 0) && (
                <div className="t-sm" style={{ marginTop: 10, color: status.ops.failed || status.ops.blocked ? 'var(--danger)' : 'var(--muted)' }}>
                  {t(`${status.ops.pending} in coda · ${status.ops.blocked} ferme · ${status.ops.failed} non riuscite`, `${status.ops.pending} queued · ${status.ops.blocked} on hold · ${status.ops.failed} failed`)}
                </div>
              )}
            </Section>

            {ops.some((op) => opLabel(op, t).bad) && (
              <Section title={t('Da controllare', 'To check')}>
                {ops.filter((op) => opLabel(op, t).bad).slice(0, 8).map((op) => {
                  const l = opLabel(op, t);
                  return (
                    <div key={op.id} className="dk-card" style={{ padding: '10px 12px', marginBottom: 8 }}>
                      <div className="t-sm" style={{ fontWeight: 700 }}>{l.kind} · {op.client_name || t('visita cancellata', 'deleted visit')}{op.start ? ' · ' + when(op.start) : ''}</div>
                      <div className="t-sm" style={{ color: 'var(--danger)', lineHeight: 1.5 }}>{op.conflict || op.error || l.status}</div>
                      {(op.status === 'failed' || op.status === 'blocked') && (
                        <button className="dk-btn dk-btn--soft" style={{ marginTop: 6 }} disabled={busy}
                          onClick={() => act(async () => { await treatwellApi.retryOp(op.id); loadOps(); }, t('Rimessa in coda', 'Queued again'))}>
                          {t('Riprova', 'Retry')}
                        </button>
                      )}
                    </div>
                  );
                })}
              </Section>
            )}

            <Section title={t('Abbinamento', 'Mapping') + (missing ? ' · ' + t(`${missing} da abbinare`, `${missing} to map`) : '')}>
              {!draft ? (
                <div className="skel" style={{ height: 120, borderRadius: 10 }} />
              ) : !status.catalog_received ? (
                <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Il plugin non ha ancora mandato l’elenco di Treatwell: arriva appena è acceso e collegato a Treatwell.', 'The plugin has not sent the Treatwell list yet: it arrives as soon as it is on and signed in to Treatwell.')}</div>
              ) : (
                <>
                  <div className="t-sm" style={{ fontWeight: 700, margin: '4px 0 6px' }}>{t('Operatrici', 'Staff')}</div>
                  {draft.staff.map((r) => (
                    <div key={r.treatwell_id} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                      <span className="t-sm" style={{ flex: 1, fontWeight: 600 }}>{r.name}</span>
                      <DkDrop value={r.operator_id} onChange={(v) => setRow('staff', 'operator_id', r.treatwell_id, v)}
                        options={[opNone, ...draft.operators.map((o) => ({ value: o.id, label: o.name }))]} />
                    </div>
                  ))}
                  <div className="t-sm" style={{ fontWeight: 700, margin: '14px 0 6px' }}>{t('Servizi', 'Services')}</div>
                  {[...draft.services].sort((a, b) => (a.service_id == null ? 0 : 1) - (b.service_id == null ? 0 : 1)).map((r) => (
                    <div key={r.treatwell_id} style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
                      <span className="t-sm" style={{ flex: 1, minWidth: 0 }}>
                        <span style={{ fontWeight: 600 }}>{r.name}</span>
                        {r.category && <span style={{ color: 'var(--muted)' }}> · {r.category}</span>}
                      </span>
                      <DkDrop value={r.service_id} onChange={(v) => setRow('services', 'service_id', r.treatwell_id, v)}
                        options={[svcNone, ...draft.local_services.map((s) => ({ value: s.id, label: s.name }))]} />
                    </div>
                  ))}
                  <button className="dk-btn dk-btn--clay" style={{ width: '100%', marginTop: 10 }} disabled={busy || !dirty} onClick={saveMapping}>
                    <Icon name="check" size={16} color="#fff" />{t('Salva abbinamento', 'Save mapping')}
                  </button>
                </>
              )}
            </Section>

            <Section title={t('Altro', 'More')}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                <button className="dk-btn dk-btn--soft" disabled={busy} onClick={() => setConfirm('import')}>
                  {t('Importa da Treatwell operatrici, servizi e clienti', 'Import staff, services and clients from Treatwell')}
                </button>
                <button className="dk-btn dk-btn--soft" disabled={busy}
                  onClick={() => act(() => treatwellApi.request('resync'), t('Riallineamento chiesto al plugin', 'Resync requested from the plugin'))}>
                  {t('Riallinea l’agenda dei prossimi 90 giorni', 'Resync the next 90 days')}
                </button>
                <button className="dk-btn dk-btn--ghost" disabled={busy} onClick={() => setConfirm('disconnect')}>
                  {t('Scollega il plugin', 'Disconnect the plugin')}
                </button>
              </div>
              {status.plugin_version && (
                <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 10 }}>
                  {t('Plugin ', 'Plugin ') + status.plugin_version + (status.venue_id ? ' · ' + t('salone Treatwell ', 'Treatwell venue ') + status.venue_id : '')}
                </div>
              )}
            </Section>
          </>
        )}
      </div>

      <DkConfirm
        open={!!confirm}
        busy={busy}
        onClose={() => setConfirm(null)}
        onConfirm={() => act(async () => {
          if (confirm === 'disconnect') setStatus(await treatwellApi.disconnect());
          else await treatwellApi.request('import');
          setConfirm(null);
        }, confirm === 'disconnect' ? t('Plugin scollegato', 'Plugin disconnected') : t('Import chiesto al plugin', 'Import requested from the plugin'))}
        title={confirm === 'disconnect' ? t('Scollegare il plugin?', 'Disconnect the plugin?') : t('Importare da Treatwell?', 'Import from Treatwell?')}
        message={confirm === 'disconnect'
          ? t('Il plugin smette subito di lavorare per questo salone e le scritture su Treatwell si spengono.', 'The plugin stops working for this salon at once and writes to Treatwell are turned off.')
          : t('Si creano le operatrici, i servizi e le clienti di Treatwell che qui non ci sono ancora. Quelli già abbinati non si toccano.', 'Treatwell staff, services and clients not here yet are created. Those already mapped are left alone.')}
        confirmLabel={confirm === 'disconnect' ? t('Scollega', 'Disconnect') : t('Importa', 'Import')}
        cancelLabel={t('Annulla', 'Cancel')} />
    </DkDrawer>
  );
}
