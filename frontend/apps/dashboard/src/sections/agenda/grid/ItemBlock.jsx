// ItemBlock — il blocco di UN servizio in vista giorno, nella colonna della
// sua operatrice: posa o attesa tratteggiate in fondo, caparra incassata,
// maniglia della durata. Lo disegna DayGrid, che gli passa la posizione
// (anche durante il trascinamento) e i gestori del puntatore.
// Senza hook: i test lo disegnano chiamandolo come una funzione.
import { Icon, statusMeta, timeLabel } from '@youty/shared';
import {
  DK_START, GRAB_CSS, PXM, TONE_BORDER, blockLook, hasNote, isBlacklisted, isNewClient, laneCss, noteTitle, operatorMark, operatorMarkMeta, resizeGripPx,
} from '../lib.js';
import { creditIcon, creditTitle } from '../../fedelta/credits.js';

/* ---------- service block (one per AppointmentService) ---------- */
export default function ItemBlock({ block, startMin, activeMin, soakMin, g0 = DK_START, lane = 0, laneCount = 1, dragging, resizing = false, tone, color, highlight = false, stay = null, linked = false, soakLabel, pxm = PXM, t, lang, canWrite, onDown, onResizeDown, onHover, onLeave, onSlotMenu }) {
  const { item, appt, isFirst, index } = block;
  const active = activeMin ?? block.activeMin ?? 0;
  const soak = soakMin ?? block.soakMin ?? 0;
  const h = (active + soak) * pxm;
  const grip = resizeGripPx(active * pxm, 9);
  /* Quante righe ci stanno: una sola (cliente, servizio, ora in fila) sotto i
   * 44 px, due (cliente e servizio) fino a 62, tre con l'orario. Prima la
   * terza riga compariva anche dove non c'era posto e usciva tagliata. */
  const compact = h < 44;
  const showTime = compact || h >= 62;
  // Visita con più servizi: senza un segno che li lega, in agenda si vedono
  // due riquadri identici a due appuntamenti diversi della stessa cliente, e
  // non si capisce né che sono una cosa sola né che si possono staccare.
  // Si contano i blocchi: gli aggiuntivi (la nail art della manicure) non lo
  // sono, stanno qui dentro come etichetta «+ Nail art».
  const total = block.total ?? (appt.items || []).length;
  const grouped = total > 1;
  const addons = block.addons || [];
  // testo scuro sui colori chiari, bianco su quelli scuri; conclusa, il
  // colore appena accennato e il testo spento (blockLook, lib/colors.js)
  const { bg, ink, done, ring } = blockLook(color, appt.status);
  // in alto a destra: la spunta di una visita conclusa, o la caparra incassata
  const badge = done ? 'done' : isFirst && appt.deposit_status === 'paid' ? 'deposit' : null;
  const client = appt.client?.full_name || appt.client_name || '';
  const sm = statusMeta(appt.status, t);
  const showStatusDot = appt.status === 'checked_in' || appt.status === 'in_progress';
  const textZ = { position: 'relative', zIndex: 2 };
  // Servizio già pagato (regalo, pagato in anticipo, seduta di un pacchetto):
  // un segno piccolo davanti al nome del servizio, del suo tipo. La
  // descrizione intera — sedute rimaste, pacchetto — sta nella scheda al
  // passaggio del mouse, non in un tooltip in più sulla griglia.
  // Un aggiuntivo (la nail art di un pacchetto) lo porta nella sua etichetta.
  const giftOf = (serviceId) => (appt.gifts || []).find((g) => g.service_id === serviceId);
  const creditMark = (g, size = 11) => (g ? (
    <span role="img" aria-label={creditTitle(g, t, lang, { code: false })} style={{ display: 'inline-flex', verticalAlign: '-1px', marginRight: size > 10 ? 4 : 3 }}>
      <Icon name={creditIcon(g)} size={size} color={ink.ink} stroke={2} />
    </span>
  ) : null);
  const giftMark = creditMark(giftOf(item.service_id));
  // Lista nera e «Nuova»: una volta per visita, sul primo servizio, come la
  // nota. L'operatrice scelta o assegnata è di OGNI servizio (ognuno ha la
  // sua). Senza i campi (visite di prima) nessun segno.
  const blacklisted = isFirst && isBlacklisted(appt);
  const fresh = isFirst && isNewClient(appt);
  const opMeta = operatorMarkMeta(operatorMark(item), t);
  return (
    <div
      data-appt={appt.id}
      onPointerDown={(e) => onDown(e)}
      onContextMenu={(e) => {
        // Sopra un appuntamento il clic sinistro apre quello esistente, quindi
        // non c'era modo di dire «qui»: il tasto destro apre il menu dello slot
        // a quell'ora, da cui si incastra una cliente sopra un'altra.
        if (!onSlotMenu) return;
        e.preventDefault();
        e.stopPropagation();
        onSlotMenu(startMin, e.clientX, e.clientY);
      }}
      title={grouped
        ? t(`Visita di ${appt.client?.full_name || ''} · servizio ${index + 1} di ${total}: trascina per spostare solo questo, o trascina la barra scura a sinistra per spostare tutta la visita, anche a un'altra operatrice`,
            `${appt.client?.full_name || ''}'s visit · service ${index + 1} of ${total}: drag to move just this one, or drag the dark bar on the left to move the whole visit, to another stylist too`)
        : undefined}
      onMouseEnter={(e) => onHover && onHover(appt, e.currentTarget, item.id)} onMouseLeave={() => onLeave && onLeave()}
      style={{
        position: 'absolute', top: (startMin - g0) * pxm + 1.5, height: h - 3,
        // Mentre si trascina il blocco torna a tutta larghezza: deve restare
        // leggibile sopra gli altri.
        ...(dragging ? { left: 4, right: 4 } : laneCss(lane, laneCount)),
        background: bg, borderRadius: 12, border: dragging ? `2px solid ${TONE_BORDER[tone] || 'var(--ink)'}` : 'none',
        // `linked`: un altro appuntamento della stessa permanenza di quello
        // aperto o indicato (lib/stay.js): si vede l'insieme
        // conclusa: niente ombra, che la stacca dalla griglia come le cose da fare
        boxShadow: dragging || resizing ? 'var(--sh-pop)' : highlight ? '0 0 0 2.5px var(--ink), 0 6px 18px rgba(17,24,39,0.18)' : linked ? '0 0 0 2px var(--clay), 0 4px 12px rgba(17,24,39,0.14)' : ring || '0 1px 3px rgba(17,24,39,0.12)',
        // Un solo zIndex: ce n'erano due nello stesso oggetto e vinceva il
        // secondo, così il blocco aperto nel pannello restava a 2 e il suo
        // contorno spariva sotto il vicino di corsia. Allungandolo, il blocco
        // resta nella sua corsia e passa SOPRA quello che copre (le corsie
        // cambiano solo al rilascio: vedi VisitBlocks), ma sotto la spina
        // della sua visita (4) e la riga dell'ora (8): a 20 le copriva.
        zIndex: dragging ? 20 : highlight || resizing || linked ? 3 : 2, overflow: 'hidden',
        // I quattro lati uno per uno: con `padding` breve accanto a
        // `paddingLeft`, a ogni cambio d'altezza (zoom, durata) React
        // riscriveva solo il breve e il rientro della spina tornava a 9 px,
        // col nome sotto la spina. La spina (12 px a sinistra) non copre il
        // testo, e il bollino della caparra non copre l'ora nei blocchi bassi.
        paddingTop: compact ? 3 : 6, paddingBottom: compact ? 3 : 6,
        paddingLeft: grouped ? 21 : compact ? 9 : 10,
        paddingRight: compact && badge ? 30 : compact ? 9 : 10,
        // Niente ingrandimento durante il trascinamento: `scale(1.03)` spostava
        // i bordi di qualche pixel (tre minuti su un blocco lungo) rispetto
        // all'orario d'arrivo, e staccava il blocco dalla spina che lo segue.
        cursor: canWrite ? 'grab' : 'pointer', ...GRAB_CSS,
        opacity: appt.status === 'no_show' ? 0.5 : dragging ? 0.92 : 1, transition: dragging ? 'none' : 'box-shadow 150ms',
        display: 'flex', flexDirection: compact ? 'row' : 'column', alignItems: compact ? 'baseline' : 'stretch', gap: compact ? 6 : 0,
      }}
    >
      {/* fase di posa: parte inferiore tratteggiata/più chiara — operatrice NON impegnata */}
      {soak > 0 && (
        <div title={soakLabel === t('ATTESA', 'WAIT') ? t('Attesa prima del trattamento successivo: l’operatrice è libera', 'Wait before the next treatment: the stylist is free') : t('Fase di posa', 'Soak phase')} style={{ position: 'absolute', left: 0, right: 0, top: active * pxm, bottom: 0, background: 'repeating-linear-gradient(135deg, rgba(255,255,255,0.62) 0 6px, rgba(255,255,255,0.14) 6px 12px)', borderTop: '1px dashed rgba(17,24,39,0.28)', borderRadius: '0 0 12px 12px', pointerEvents: 'none', display: 'grid', placeItems: 'center', zIndex: 1 }}>
          {soak * pxm > 20 && <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '0.06em', color: 'var(--ink-2)', opacity: 0.7 }}>{soakLabel || t('POSA', 'SOAK')}</span>}
        </div>
      )}
      {badge === 'deposit' && (
        <div title={t('Caparra incassata', 'Deposit collected')} style={{ position: 'absolute', top: 5, right: 5, width: 22, height: 22, borderRadius: 7, background: 'var(--surface)', border: '1.5px solid var(--ok)', display: 'grid', placeItems: 'center', boxShadow: '0 1px 2px rgba(17,24,39,0.12)', zIndex: 3 }}>
          <Icon name="wallet" size={13} color="var(--ok)" stroke={2} />
        </div>
      )}
      {badge === 'done' && (
        <div data-done="" title={t('Conclusa: conto chiuso', 'Done: bill closed')} style={{ position: 'absolute', top: 5, right: 5, width: 20, height: 20, borderRadius: 99, background: 'var(--ok)', display: 'grid', placeItems: 'center', boxShadow: '0 0 0 2px var(--surface)', zIndex: 3 }}>
          <Icon name="check" size={12} color="#FFFFFF" stroke={3} />
        </div>
      )}
      {/* Chi, poi cosa, poi quando: in reception la prima domanda davanti a un
          blocco è «chi arriva?». Prima il nome della cliente era la riga più
          piccola e più chiara, sotto servizio e orario. Nei blocchi bassi
          tutto su una riga: cliente, servizio, ora. */}
      <div style={{ ...textZ, fontWeight: 700, fontSize: 12.5, color: ink.ink, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', lineHeight: 1.25, flex: compact ? '0 1 auto' : 'none', minWidth: 0, paddingRight: !compact && badge ? 24 : 0 }}>
        {/* arrivata / in corso: il pallino accanto al nome, visibile in ogni altezza */}
        {showStatusDot && <span title={sm.label} style={{ display: 'inline-block', verticalAlign: 'middle', width: 7, height: 7, borderRadius: 99, background: sm.color, marginRight: 5, marginTop: -2, boxShadow: '0 0 0 1.5px rgba(255,255,255,0.8)' }} />}
        {/* la permanenza: altri appuntamenti della cliente attaccati a questo */}
        {stay && isFirst && (
          <span title={t(`Stessa permanenza: ${stay.size} appuntamenti di fila della cliente`, `Same stay: ${stay.size} back-to-back appointments of this client`)}
            style={{ display: 'inline-grid', verticalAlign: 'middle', marginRight: 4, marginTop: -2 }}>
            <Icon name="link" size={12} color={ink.ink} stroke={2.2} />
          </span>
        )}
        {/* c'è una nota: il segno sul primo servizio, il testo al passaggio
            del mouse (e nella scheda): prima per saperlo bisognava aprirlo */}
        {blacklisted && (
          <span data-blacklist="" role="img" aria-label={t('Cliente in lista nera', 'Blacklisted client')} title={t('Cliente in lista nera', 'Blacklisted client')}
            style={{ display: 'inline-grid', placeItems: 'center', verticalAlign: 'middle', width: 14, height: 14, borderRadius: 99, background: 'var(--danger)', marginRight: 4, marginTop: -2, boxShadow: '0 0 0 1.5px rgba(255,255,255,0.8)' }}>
            <Icon name="lock" size={9} color="#FFFFFF" stroke={2.6} />
          </span>
        )}
        {isFirst && hasNote(appt) && (
          <span data-note="" role="img" aria-label={t('Con nota', 'Has a note')} title={noteTitle(appt, t)}
            style={{ display: 'inline-grid', verticalAlign: 'middle', marginRight: 4, marginTop: -2 }}>
            <Icon name="message" size={12} color={ink.ink} stroke={2.2} />
          </span>
        )}
        {!client && giftMark}
        {client || item.service_name}
      </div>
      {client && (
        <div style={{ ...textZ, fontSize: 11.5, fontWeight: 500, color: ink.sub, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', lineHeight: 1.25, flex: compact ? 1 : 'none', minWidth: 0, marginTop: compact ? 0 : 1 }}>
          {giftMark}{item.service_name}
          {/* gli aggiuntivi di questo servizio: niente blocco (durano 0
              minuti), un'etichetta accanto al servizio durante il quale si fanno;
              se anche l'aggiuntivo è già pagato, il segno del suo tipo sta lì */}
          {addons.map((x) => (
            <span key={x.id} data-addon={x.id} title={t('Aggiuntivo: si fa durante questo servizio', 'Add-on: done during this service')}
              style={{ marginLeft: 5, fontSize: 10.5, fontWeight: 700, color: ink.ink, background: ink.chip, borderRadius: 5, padding: '0 4px' }}>
              {creditMark(giftOf(x.service_id), 10)}+ {x.service_name}
            </span>
          ))}
        </div>
      )}
      {!client && addons.length > 0 && (
        <div style={{ ...textZ, fontSize: 10.5, fontWeight: 700, color: ink.sub, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', lineHeight: 1.25, minWidth: 0 }}>
          {addons.map((x) => '+ ' + x.service_name).join(' ')}
        </div>
      )}
      {showTime && <div style={{ ...textZ, display: 'flex', alignItems: 'center', gap: 5, marginTop: compact ? 0 : 2, flexShrink: 0 }}>
        {/* nei blocchi bassi solo l'inizio, anche trascinando: con la fine il
            nome della cliente si riduceva a «…» proprio mentre la si sposta
            (l'orario intero lo dice il badge accanto al puntatore) */}
        <span className="tabnum" style={{ fontSize: 11, fontWeight: 600, color: ink.sub, whiteSpace: 'nowrap' }}>{timeLabel(startMin)}{!compact ? '–' + timeLabel(startMin + active + soak) : ''}</span>
        {grouped && (
          <span className="tabnum" style={{ fontSize: 9.5, fontWeight: 800, letterSpacing: '0.02em', color: ink.ink, background: ink.chip, borderRadius: 5, padding: '1px 4px', flexShrink: 0 }}>{index + 1}/{total}</span>
        )}
        {fresh && (
          <span data-new="" title={t('Nuova cliente: prima visita in salone', 'New client: first visit')}
            style={{ fontSize: 9.5, fontWeight: 800, color: ink.ink, background: ink.chip, borderRadius: 5, padding: '1px 4px', flexShrink: 0 }}>{t('Nuova', 'New')}</span>
        )}
        {opMeta && (
          <span data-op-mark={operatorMark(item)} role="img" aria-label={opMeta.label} title={`${opMeta.label}: ${opMeta.title}`} style={{ display: 'inline-grid', flexShrink: 0 }}>
            <Icon name={opMeta.icon} size={10} color={ink.sub} stroke={2.2} />
          </span>
        )}
      </div>}
      {canWrite && !dragging && grip > 0 && (
        <div className="dk-resize-handle" onPointerDown={onResizeDown} title={t('Trascina per cambiare il tempo attivo', 'Drag to change the active time')} style={{ position: 'absolute', left: 0, right: 0, top: soak > 0 ? active * pxm - Math.ceil(grip / 2) : undefined, bottom: soak > 0 ? undefined : 0, height: grip, cursor: 'ns-resize', display: 'grid', placeItems: 'center', ...GRAB_CSS, zIndex: 3 }}>
          <div style={{ width: 26, height: 3, borderRadius: 99, background: 'rgba(17,24,39,0.35)' }} />
        </div>
      )}
    </div>
  );
}
