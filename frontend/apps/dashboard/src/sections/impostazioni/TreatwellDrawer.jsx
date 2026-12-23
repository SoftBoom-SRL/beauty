// TreatwellDrawer.jsx — «Collegamento agenda esterna» (backend: apps/treatwell).
// Il plugin per Chrome «YouRang Collegamento Agenda», sul computer della
// reception, tiene allineata l'agenda con il gestionale della reception: porta
// qui gli appuntamenti presi là, e scrive là quelli presi qui (assistente
// vocale, app, dashboard). Agli utenti il gestionale non si nomina.
//
// Il pannello deve bastare da solo a chi non è pratico: guida l'installazione
// passo per passo (scarica, aggiungi a Chrome, collega, login), si accorge da
// sé se il plugin è installato in questo Chrome e se è aggiornato, e spiega
// cosa fare quando qualcosa non va.
//
// Con più sedi ogni sede può avere il suo collegamento (la sua venue, il suo
// computer con il plugin): «Sedi collegate» li elenca e il pannello mostra quello
// scelto (`connId`; null = quello che dà il server, il primo del salone). Con
// una sede sola, o finché non se ne collega un'altra, il pannello è quello di prima.
import { useEffect, useRef, useState } from 'react';
import { API_URL, Icon, Toggle, fmtDate, fmtTime, toastApiError } from '@youty/shared';
import DkDrawer from '../../ui/DkDrawer.jsx';
import DrawerHead from '../../ui/DrawerHead.jsx';
import DkConfirm from '../../ui/DkConfirm.jsx';
import UnsavedDialog from '../../ui/UnsavedDialog.jsx';
import DkDrop from '../../ui/DkDrop.jsx';
import { useDash } from '../../ctx.jsx';
import { useLeaveGuard } from '../../hooks/useLeaveGuard.js';
import { treatwellApi } from '../../api/integrations.js';
import { CopyField } from './lib.jsx';
import {
  EXTENSIONS_PAGE, PLUGIN_INFO_URL, PLUGIN_NAME, TONE_COLOR, addConnectionState, browserKind, connectionLabel,
  connectionRows, hasLocationChoice, installSteps, linkState, locationHint, locationOptions, mappingChanges, opLabel, pingPlugin,
  pluginUpdate, sendCodeToPlugin, stateText, unmappedCount,
} from './treatwell.js';

function Section({ title, children }) {
  return (
    <div style={{ marginTop: 22 }}>
      <div className="t-sm" style={{ fontWeight: 700, textTransform: 'uppercase', letterSpacing: '.04em', color: 'var(--muted)', marginBottom: 8 }}>{title}</div>
      {children}
    </div>
  );
}

function Step({ n, done, title, children }) {
  return (
    <div style={{ display: 'flex', gap: 12, padding: '12px 0', borderTop: '1px solid var(--hair)' }}>
      <span style={{
        width: 26, height: 26, borderRadius: 99, flexShrink: 0, display: 'grid', placeItems: 'center', fontWeight: 800, fontSize: 13,
        background: done ? 'var(--ok-tint)' : 'var(--surface-2)', color: done ? 'var(--ok)' : 'var(--ink-2)',
      }}>
        {done ? <Icon name="check" size={14} color="var(--ok)" stroke={2.6} /> : n}
      </span>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ fontWeight: 700, fontSize: 14.5, color: done ? 'var(--muted)' : 'var(--ink)' }}>{title}</div>
        {!done && <div className="t-sm" style={{ color: 'var(--ink-2)', lineHeight: 1.55, marginTop: 4 }}>{children}</div>}
      </div>
    </div>
  );
}

export default function TreatwellDrawer({ onClose, onChange }) {
  const { t, lang, fireToast, locations } = useDash();
  const when = (x) => fmtDate(x, lang, { weekday: false }) + ' ' + fmtTime(x);
  const [status, setStatus] = useState(null);
  const [plugin, setPlugin] = useState(null);     // il plugin di questo Chrome, se c'è: { version, paired, … }
  const [latest, setLatest] = useState(null);     // { version, file, folder } dello zip pubblicato
  const [code, setCode] = useState(null);         // { code, expires_at } se il plugin non l'ha preso da solo
  const [mapping, setMapping] = useState(null);
  const [draft, setDraft] = useState(null);
  const [ops, setOps] = useState([]);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(null);   // 'disconnect' | 'import' | 'remove'
  const [help, setHelp] = useState(false);
  const [connId, setConnId] = useState(null);     // il collegamento mostrato (null = il primo del salone)
  const [adding, setAdding] = useState(null);     // «Collega un'altra sede»: la sede scelta, o null se chiuso
  const browser = browserKind();

  // La riga in Impostazioni mostra lo stesso stato: le si passa ogni lettura.
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  // Una risposta arrivata dopo il cambio di sede è di un altro collegamento: si scarta.
  const connRef = useRef(connId);
  connRef.current = connId;
  const fresh = (id) => connRef.current === id;
  const load = () => {
    const id = connId;
    return treatwellApi.status(id).then((s) => {
      if (!fresh(id)) return null;
      setStatus(s); onChangeRef.current?.(s); return s;
    }).catch(() => { if (fresh(id)) setStatus(null); });
  };
  const loadOps = () => {
    const id = connId;
    return treatwellApi.ops(id).then((o) => { if (fresh(id)) setOps(o); }).catch(() => { if (fresh(id)) setOps([]); });
  };
  const loadMapping = () => {
    const id = connId;
    return treatwellApi.mapping(id).then((m) => { if (fresh(id)) { setMapping(m); setDraft(m); } })
      .catch(() => { if (fresh(id)) setMapping(null); });
  };
  // Da capo: stato, coda e abbinamento del collegamento mostrato.
  const reload = () => {
    setMapping(null); setDraft(null); setOps([]); setCode(null);
    const l = loaders.current;
    l.load().then((s) => { if (s?.paired) { l.loadOps(); l.loadMapping(); } });
  };
  const loaders = useRef(null);
  loaders.current = { load, loadOps, loadMapping, reload, hasMapping: () => !!mapping };

  // All'apertura e a ogni cambio di sede.
  useEffect(() => { loaders.current.reload(); }, [connId]);

  useEffect(() => {
    const l = () => loaders.current;
    fetch(PLUGIN_INFO_URL + '?t=' + Date.now()).then((r) => (r.ok ? r.json() : null)).then(setLatest).catch(() => setLatest(null));
    pingPlugin().then(setPlugin);
    // Il plugin si installa e si collega mentre il pannello è aperto: lo stato si
    // rilegge da solo (dal portale ogni 10 s, dal plugin di questo Chrome ogni 3 s).
    const slow = setInterval(() => {
      l().load().then((s) => { if (s?.paired && !l().hasMapping()) l().loadMapping(); });
      l().loadOps();
    }, 10000);
    const fast = setInterval(() => pingPlugin().then(setPlugin), 3000);
    return () => { clearInterval(slow); clearInterval(fast); };
  }, []);

  // Torna true se è andata: la domanda sull'abbinamento non salvato ne ha bisogno.
  const act = async (fn, okMsg) => {
    setBusy(true);
    try {
      await fn();
      if (okMsg) fireToast({ msg: okMsg, icon: 'check' });
      return true;
    } catch (err) { toastApiError(err, fireToast, t); return false; }
    finally { setBusy(false); }
  };

  const pair = () => act(async () => {
    const issued = await treatwellApi.pairing(connId);
    const taken = await sendCodeToPlugin(issued.code, API_URL);
    if (taken) {
      setCode(null);
      fireToast({ msg: t('Plugin collegato a questo salone', 'Plugin connected to this salon'), icon: 'check' });
      setTimeout(() => {
        const l = loaders.current;
        l.load().then((s) => { if (s?.paired) { l.loadOps(); l.loadMapping(); } });
      }, 1500);
    } else {
      setCode(issued);
    }
  });

  const addConnection = () => act(async () => {
    const s = await treatwellApi.addConnection(adding);
    setAdding(null);
    setConnId(s.connection_id);
  }, t('Sede aggiunta: collega il computer della sua reception', 'Location added: connect its front-desk computer'));

  const saveMapping = () => act(async () => {
    const m = await treatwellApi.saveMapping(mappingChanges(mapping, draft), connId);
    setMapping(m);
    setDraft(m);
    loadOps();
  }, t('Abbinamento salvato', 'Mapping saved'));

  const setRow = (rows, key, treatwellId, value) => setDraft((d) => ({
    ...d, [rows]: d[rows].map((r) => (r.treatwell_id === treatwellId ? { ...r, [key]: value } : r)),
  }));

  const state = linkState(status);
  const info = stateText(status, t, when);
  const steps = installSteps({ browser, plugin, status });
  const allDone = steps.every((s) => s.done);
  const update = pluginUpdate(plugin, status, latest);
  const folder = latest?.folder || 'yourang-collegamento-agenda';
  const changes = mappingChanges(mapping, draft);
  const dirty = changes.staff.length + changes.services.length > 0;
  /* L'abbinamento è di un collegamento: passando a un'altra sede (o chiudendo)
   * quello non salvato spariva senza dirlo (11-08 della revisione del 22/12/2026). */
  const { asking, stay, discard, leave } = useLeaveGuard(() => dirty, { page: true, about: connId });
  const close = () => leave(onClose);
  const missing = unmappedCount(draft);
  const opNone = { value: null, label: t('— non abbinata —', '— not mapped —') };
  const svcNone = { value: null, label: t('— non abbinato —', '— not mapped —') };
  const done = Object.fromEntries(steps.map((s) => [s.key, s.done]));
  // Più sedi: l'elenco dei collegamenti, solo quando c'è qualcosa da scegliere o da aggiungere.
  const rows = connectionRows(status, locations, t);
  const more = addConnectionState(status, locations, t);
  const showConnections = hasLocationChoice(locations) && (rows.length > 1 || more.show);
  const selected = rows.find((r) => r.selected);

  return (
    <DkDrawer open onClose={close}>
      <DrawerHead onClose={close} title={t('Collegamento agenda esterna', 'External calendar link')}
        sub={t('L’agenda allineata con il gestionale della reception, in tempo reale', 'The calendar kept in sync with the front-desk software, in real time')} />

      <div className="scroll" style={{ flex: 1, overflowY: 'auto', padding: '18px 22px 30px' }}>
        {showConnections && (
          <div style={{ marginBottom: 16 }}>
            <div className="t-sm" style={{ fontWeight: 700, textTransform: 'uppercase', letterSpacing: '.04em', color: 'var(--muted)', marginBottom: 8 }}>
              {t('Sedi collegate', 'Linked locations')}
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {rows.map((r) => (
                <button key={r.id} className={'dk-btn ' + (r.selected ? 'dk-btn--soft' : 'dk-btn--ghost')} disabled={busy}
                  onClick={() => { if (!r.selected) leave(() => setConnId(r.id)); }} style={{ fontWeight: r.selected ? 800 : 600 }}>
                  <span style={{ width: 8, height: 8, borderRadius: 99, background: TONE_COLOR[r.tone] }} />
                  {r.label}{r.problems ? ` · ${r.problems}` : ''}
                </button>
              ))}
            </div>
            {more.show && (adding == null ? (
              <div style={{ marginTop: 10 }}>
                <button className="dk-btn dk-btn--soft" disabled={busy || !!more.blocked} onClick={() => setAdding(more.free[0].id)}>
                  <Icon name="plus" size={15} />{t('Collega un’altra sede', 'Link another location')}
                </button>
                <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginTop: 6 }}>
                  {more.blocked || t('Per una sede con il suo salone sul gestionale: ci vuole il plugin sul computer della sua reception. Le scritture partono spente.',
                    'For a location with its own salon in the front-desk software: it needs the plugin on its front-desk computer. Writes start off.')}
                </div>
              </div>
            ) : (
              <div className="dk-card" style={{ marginTop: 10, padding: 12 }}>
                <div className="t-sm" style={{ fontWeight: 700, marginBottom: 8 }}>{t('Quale sede colleghi?', 'Which location do you link?')}</div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <DkDrop value={adding} options={more.free.map((l) => ({ value: l.id, label: l.name }))} onChange={setAdding} />
                  <button className="dk-btn dk-btn--clay" disabled={busy} onClick={() => leave(addConnection)}>{t('Collega', 'Link')}</button>
                  <button className="dk-btn dk-btn--ghost" disabled={busy} onClick={() => setAdding(null)}>{t('Annulla', 'Cancel')}</button>
                </div>
              </div>
            ))}
            {selected && !selected.primary && (
              <button className="dk-btn dk-btn--ghost" style={{ marginTop: 10 }} disabled={busy} onClick={() => setConfirm('remove')}>
                {t(`Togli il collegamento di ${selected.label}`, `Remove the link of ${selected.label}`)}
              </button>
            )}
          </div>
        )}

        <div className="dk-card" style={{ padding: 14, display: 'flex', gap: 12, alignItems: 'flex-start' }}>
          <span style={{ width: 10, height: 10, borderRadius: 99, marginTop: 5, background: TONE_COLOR[info.tone], flexShrink: 0 }} />
          <div style={{ minWidth: 0 }}>
            {showConnections && status && (
              <div className="t-sm" style={{ color: 'var(--muted)', fontWeight: 700 }}>{connectionLabel(status, locations, t)}</div>
            )}
            <div style={{ fontWeight: 700, fontSize: 15 }}>{info.title}</div>
            {info.sub && <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginTop: 3 }}>{info.sub}</div>}
            {status?.last_error && state !== 'unpaired' && (
              <div className="t-sm" style={{ color: 'var(--danger)', lineHeight: 1.5, marginTop: 6 }}>{status.last_error}</div>
            )}
          </div>
        </div>

        {update && (
          <div className="dk-card" style={{ padding: 12, marginTop: 12, background: 'var(--warn-tint)', borderColor: 'var(--warn)' }}>
            <div className="t-sm" style={{ lineHeight: 1.55 }}>
              <b>{t('C’è una versione nuova del plugin', 'A new plugin version is available')}</b> ({update.from} → {update.to}).{' '}
              {update.here
                ? t('Scaricala, sostituisci la cartella di prima con quella nuova e in ', 'Download it, replace the old folder with the new one and in ')
                : t('Sul computer della reception scaricala, sostituisci la cartella di prima con quella nuova e in ', 'On the front-desk computer download it, replace the old folder with the new one and in ')}
              <code>{EXTENSIONS_PAGE}</code>{t(' premi la freccia circolare «Ricarica» sul plugin.', ' press the circular «Reload» arrow on the plugin.')}
            </div>
            <a className="dk-btn dk-btn--soft" style={{ marginTop: 8, display: 'inline-flex', textDecoration: 'none' }} href={latest.file} download>
              {t('Scarica la versione nuova', 'Download the new version')}
            </a>
          </div>
        )}

        {!allDone && (
          <Section title={t('Come si collega, passo per passo', 'How to connect, step by step')}>
            <Step n={1} done={done.browser} title={t('Usa Google Chrome sul computer della reception', 'Use Google Chrome on the front-desk computer')}>
              {t('Apri questa pagina con Google Chrome, sullo stesso computer dove la reception usa il gestionale. Con questo browser il plugin non si può installare.',
                'Open this page with Google Chrome, on the same computer where the front desk uses its software. The plugin cannot be installed in this browser.')}
            </Step>
            <Step n={2} done={done.download} title={t('Scarica il plugin', 'Download the plugin')}>
              <a className="dk-btn dk-btn--clay" style={{ display: 'inline-flex', margin: '4px 0 8px', textDecoration: 'none' }} href={latest?.file || '/plugin/yourang-collegamento-agenda.zip'} download>
                <Icon name="chevD" size={15} color="#fff" />{t('Scarica il plugin', 'Download the plugin')}{latest?.version ? ` (${latest.version})` : ''}
              </a>
              <div>
                {t('Apri il file scaricato: compare la cartella ', 'Open the downloaded file: the folder ')}<b>{folder}</b>
                {t('. Spostala in Documenti e non cancellarla: Chrome la usa ogni giorno.', ' appears. Move it to Documents and do not delete it: Chrome uses it every day.')}
              </div>
            </Step>
            <Step n={3} done={done.install} title={t('Aggiungilo a Chrome', 'Add it to Chrome')}>
              <ol style={{ margin: '2px 0 8px', paddingLeft: 18 }}>
                <li>{t('Copia questo indirizzo, incollalo nella barra di Chrome e premi Invio:', 'Copy this address, paste it in the Chrome address bar and press Enter:')}</li>
              </ol>
              <CopyField value={EXTENSIONS_PAGE} t={t} fireToast={fireToast} />
              <ol start={2} style={{ margin: '8px 0 0', paddingLeft: 18 }}>
                <li>{t('In alto a destra accendi ', 'At the top right turn on ')}<b>{t('Modalità sviluppatore', 'Developer mode')}</b>.</li>
                <li>{t('Premi ', 'Press ')}<b>{t('Carica estensione non pacchettizzata', 'Load unpacked')}</b>{t(' e scegli la cartella ', ' and choose the folder ')}<b>{folder}</b>.</li>
                <li>{t('Clicca il pezzo di puzzle accanto alla barra degli indirizzi e fissa ', 'Click the puzzle piece next to the address bar and pin ')}<b>{PLUGIN_NAME}</b>{t(' con la puntina.', ' with the pin.')}</li>
              </ol>
              <div style={{ marginTop: 8, color: 'var(--muted)' }}>
                {t('Quando è aggiunto, questo passo si spunta da solo.', 'Once it is added, this step ticks itself.')}
              </div>
            </Step>
            <Step n={4} done={done.pair} title={t('Collega questo computer al salone', 'Connect this computer to the salon')}>
              <button className="dk-btn dk-btn--clay" style={{ margin: '4px 0' }} disabled={busy} onClick={pair}>
                <Icon name="link" size={16} color="#fff" />{t('Collega questo computer', 'Connect this computer')}
              </button>
              {code && (
                <div className="dk-card" style={{ marginTop: 8, padding: 12, textAlign: 'center' }}>
                  <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Il plugin non è in questo Chrome: sul computer della reception clicca l’icona YouRang e scrivi questo codice', 'The plugin is not in this Chrome: on the front-desk computer click the YouRang icon and type this code')}</div>
                  <div style={{ fontSize: 32, fontWeight: 800, letterSpacing: '.18em', margin: '6px 0' }}>{code.code}</div>
                  <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Vale fino alle ', 'Valid until ') + fmtTime(code.expires_at)}</div>
                </div>
              )}
            </Step>
            <Step n={5} done={done.login} title={t('Accedi al gestionale dal plugin', 'Sign in to the front-desk software from the plugin')}>
              {t('Clicca l’icona YouRang nella barra di Chrome e inserisci email e password con cui la reception entra nel gestionale. Restano solo su quel computer, cifrate: servono al plugin per rientrare da solo.',
                'Click the YouRang icon in the Chrome toolbar and enter the email and password the front desk uses for its software. They stay on that computer only, encrypted: the plugin uses them to sign in again by itself.')}
            </Step>
            <Step n={6} done={done.keep} title={t('Lascia Chrome aperto', 'Leave Chrome open')}>
              {t('Il computer della reception deve restare acceso con Chrome aperto. La scheda del gestionale la apre e la tiene aperta il plugin; il semaforo del plugin verde vuol dire che è tutto a posto.',
                'The front-desk computer must stay on with Chrome open. The plugin opens and keeps the software tab open by itself; a green light on the plugin means everything is fine.')}
            </Step>
            {plugin && (
              <div className="t-sm" style={{ color: 'var(--ok)', marginTop: 4 }}>
                {t('Plugin trovato in questo Chrome', 'Plugin found in this Chrome')} · {t('versione', 'version')} {plugin.version}
              </div>
            )}
          </Section>
        )}

        <Section title={t('Se qualcosa non va', 'If something goes wrong')}>
          <button className="dk-btn dk-btn--ghost" onClick={() => setHelp((h) => !h)} style={{ width: '100%', justifyContent: 'space-between' }}>
            {t('Risposte ai problemi più comuni', 'Answers to common problems')}<Icon name={help ? 'chevD' : 'chevR'} size={14} />
          </button>
          {help && (
            <ul className="t-sm" style={{ lineHeight: 1.6, color: 'var(--ink-2)', paddingLeft: 18, marginTop: 10 }}>
              <li><b>{t('Semaforo rosso «Portale non raggiungibile»', 'Red light «Portal unreachable»')}</b>: {t('controlla la connessione a internet; il plugin riprova da solo.', 'check the internet connection; the plugin retries by itself.')}</li>
              <li><b>{t('«Serve il login al gestionale» o «Credenziali sbagliate»', '«Front-desk software login needed» or «Wrong credentials»')}</b>: {t('clicca l’icona YouRang e reinserisci email e password del gestionale.', 'click the YouRang icon and enter the software email and password again.')}</li>
              <li><b>{t('«Login del gestionale di un altro salone»', '«Login of another salon»')}</b>: {t('nel plugin va usato l’utente del gestionale di questo salone.', 'the plugin must use this salon’s software user.')}</li>
              <li><b>{t('Il plugin è sparito da Chrome', 'The plugin disappeared from Chrome')}</b>: {t('la cartella è stata spostata o cancellata. Scaricalo di nuovo (passo 2) e aggiungilo (passo 3).', 'its folder was moved or deleted. Download it again (step 2) and add it (step 3).')}</li>
              <li><b>{t('Cambio di computer', 'Changing computer')}</b>: {t('installa il plugin sul computer nuovo e premi «Collega questo computer» da lì: quello vecchio si scollega da solo.', 'install the plugin on the new computer and press «Connect this computer» from there: the old one disconnects by itself.')}</li>
              <li><b>{t('Computer spento la sera', 'Computer off at night')}</b>: {t('nessun problema: le prenotazioni restano in coda e passano appena si riaccende.', 'no problem: bookings stay queued and go through as soon as it is back on.')}</li>
            </ul>
          )}
        </Section>

        {status?.paired && (
          <>
            <Section title={t('Scritture sul gestionale', 'Writes to the front-desk software')}>
              <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
                <span style={{ opacity: busy ? 0.55 : 1, pointerEvents: busy ? 'none' : 'auto', marginTop: 2 }}>
                  <Toggle on={!!status.writes_enabled} onChange={(on) => act(async () => setStatus(await treatwellApi.setWrites(on, connId)))}
                    label={t('Scritture sul gestionale', 'Writes to the front-desk software')} />
                </span>
                <span className="t-sm" style={{ lineHeight: 1.5 }}>
                  <b>{t('Scrivi sul gestionale le prenotazioni prese qui', 'Write bookings made here to the front-desk software')}</b><br />
                  <span style={{ color: 'var(--muted)' }}>{t('Assistente vocale, app e dashboard: prenotazioni, spostamenti e disdette arrivano sul gestionale in pochi secondi. Accendila dopo aver controllato l’abbinamento qui sotto: ci vanno anche le visite future già prese qui.', 'Voice assistant, app and dashboard: bookings, moves and cancellations reach the software within seconds. Turn it on after checking the mapping below: future visits already booked here are written too.')}</span>
                </span>
              </div>
              {status.ops && (status.ops.pending + status.ops.blocked + status.ops.failed > 0) && (
                <div className="t-sm" style={{ marginTop: 10, color: status.ops.failed || status.ops.blocked ? 'var(--danger)' : 'var(--muted)' }}>
                  {t(`${status.ops.pending} in coda · ${status.ops.blocked} ferme · ${status.ops.failed} non riuscite`, `${status.ops.pending} queued · ${status.ops.blocked} on hold · ${status.ops.failed} failed`)}
                </div>
              )}
            </Section>

            {/* con più sedi: quale sede corrisponde al salone sul gestionale */}
            {hasLocationChoice(locations) && (
              <Section title={t('Sede collegata', 'Linked location')}>
                <div style={{ opacity: busy ? 0.55 : 1, pointerEvents: busy ? 'none' : 'auto' }}>
                  <DkDrop value={status.location_id ?? null} options={locationOptions(locations, t, status)}
                    onChange={(v) => act(async () => setStatus(await treatwellApi.setLocation(v, connId)), t('Sede collegata salvata', 'Linked location saved'))} />
                </div>
                <div className="t-sm" style={{ color: 'var(--muted)', lineHeight: 1.5, marginTop: 8 }}>{locationHint(status, locations, t)}</div>
              </Section>
            )}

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
                <div className="t-sm" style={{ color: 'var(--muted)' }}>{t('Il plugin non ha ancora mandato l’elenco del gestionale: arriva appena è acceso e collegato al gestionale.', 'The plugin has not sent the software list yet: it arrives as soon as it is on and signed in.')}</div>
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
                  {t('Importa dal gestionale operatrici, servizi e clienti', 'Import staff, services and clients from the software')}
                </button>
                <button className="dk-btn dk-btn--soft" disabled={busy}
                  onClick={() => act(() => treatwellApi.request('resync', connId), t('Riallineamento chiesto al plugin', 'Resync requested from the plugin'))}>
                  {t('Riallinea l’agenda dei prossimi sei mesi', 'Resync the next six months')}
                </button>
                <a className="dk-btn dk-btn--ghost" style={{ textDecoration: 'none' }} href={latest?.file || '/plugin/yourang-collegamento-agenda.zip'} download>
                  {t('Scarica il plugin', 'Download the plugin')}{latest?.version ? ` (${latest.version})` : ''}
                </a>
                <button className="dk-btn dk-btn--ghost" disabled={busy} onClick={() => setConfirm('disconnect')}>
                  {t('Scollega il plugin', 'Disconnect the plugin')}
                </button>
              </div>
              {status.plugin_version && (
                <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 10 }}>
                  {t('Plugin collegato: versione ', 'Connected plugin: version ') + status.plugin_version}
                </div>
              )}
            </Section>
          </>
        )}
      </div>

      <UnsavedDialog open={asking} busy={busy} t={t} onStay={stay} onDiscard={discard}
        message={t('L’abbinamento di operatrici e servizi non è ancora salvato.', 'The staff and service mapping is not saved yet.')}
        onSave={async () => { if (await saveMapping()) discard(); else stay(); }} />

      <DkConfirm
        open={!!confirm}
        busy={busy}
        onClose={() => setConfirm(null)}
        onConfirm={() => act(async () => {
          if (confirm === 'disconnect') setStatus(await treatwellApi.disconnect(connId));
          else if (confirm === 'remove') {
            await treatwellApi.removeConnection(status.connection_id);
            // Si torna al collegamento di default (il primo del salone).
            if (connId == null) reload(); else setConnId(null);
          } else await treatwellApi.request('import', connId);
          setConfirm(null);
        }, {
          disconnect: t('Plugin scollegato', 'Plugin disconnected'),
          remove: t('Collegamento della sede tolto', 'Location link removed'),
        }[confirm] || t('Import chiesto al plugin', 'Import requested from the plugin'))}
        title={{
          disconnect: t('Scollegare il plugin?', 'Disconnect the plugin?'),
          remove: t(`Togliere il collegamento di ${selected?.label || ''}?`, `Remove the link of ${selected?.label || ''}?`),
        }[confirm] || t('Importare dal gestionale?', 'Import from the software?')}
        message={{
          disconnect: t('Il plugin smette subito di lavorare per questo salone e le scritture sul gestionale si spengono.', 'The plugin stops working for this salon at once and writes to the software are turned off.'),
          remove: t('Il plugin di quella sede smette di lavorare, e il suo abbinamento e la sua coda si cancellano. Le visite restano in agenda e sul gestionale non si tocca niente.',
            'The plugin of that location stops working, and its mapping and queue are deleted. Visits stay in the calendar and nothing is touched in the software.'),
        }[confirm] || t('Si creano le operatrici, i servizi e le clienti del gestionale che qui non ci sono ancora. Quelli già abbinati non si toccano.', 'Staff, services and clients of the software not here yet are created. Those already mapped are left alone.')}
        confirmLabel={{ disconnect: t('Scollega', 'Disconnect'), remove: t('Togli', 'Remove') }[confirm] || t('Importa', 'Import')}
        cancelLabel={t('Annulla', 'Cancel')} />
    </DkDrawer>
  );
}
