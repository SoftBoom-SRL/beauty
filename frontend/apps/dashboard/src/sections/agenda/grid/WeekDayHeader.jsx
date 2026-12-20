// WeekDayHeader — la testata di un giorno in vista settimana: giorno e data
// (il clic apre il giorno), appuntamenti e incasso, i pallini degli stati e
// le testate delle sotto-colonne delle operatrici, con la stessa tinta dei
// blocchi. Senza hook: nei test fa parte di WeekView.
import { Icon, parseISO, statusMeta } from '@youty/shared';
import { DOW_EN, DOW_IT, WEEK_DAY_BORDER, WEEK_TODAY_BG, apptRevenue, fmtMoney, initialsOf, opColumnTint, opDisplay } from '../lib.js';
import { shiftText } from '../lib/week.js';

/** `day` = il giorno di weekDays (lib/week.js), `index` = 0 lunedì … 6
 *  domenica; `isTargetDay`: il giorno d'arrivo del trascinamento; `setOpTip`
 *  mostra il nome intero dell'operatrice sopra la sua sotto-colonna; `grip`
 *  = i gestori della maniglia sul bordo destro (useGridWidth), o null. */
/** `onMoney(date, rect)` / `onMoneyLeave`: la scheda dei soldi del giorno al
 *  passaggio sulla testata (DayMoneyCard), o null se gli importi sono spenti. */
/** `onOpenOpDay({ opId, name, date, x, y })`: la sotto-colonna apre «Orario
 *  di questo giorno» (solo con il permesso «team»; null = come prima). */
export default function WeekDayHeader({ day, index, width, isToday, isTargetDay, showRevenue, t, lang, onOpenDay, colorOf, opFirsts, setOpTip, grip = null, last = false, onMoney = null, onMoneyLeave = null, onOpenOpDay = null }) {
  // le visite, non i blocchi: una visita a più parti si somma una volta sola
  const rev = apptRevenue(day.visits ?? day.list);   // il no-show non entra, come nel mese
  const num = parseISO(day.date).getDate();
  const statuses = Object.entries(day.by_status || {});
  // nessuna in turno (con i turni): «Libero» faceva pensare a un giorno da
  // prenotare. Lo calcola trimWeek prima di togliere le colonne di chi è a riposo.
  const nobody = day.nobody ?? (!!day.usesShifts && day.dayOps.length > 0 && day.dayOps.every((o) => o.shift && !o.shift.windows.length));
  // le colonne nascoste di chi non è in turno («Chi non è in turno»:
  // Nascondi). Non in un giorno chiuso o senza nessuna in turno: lì lo dice
  // già la testata, e «9» sopra la domenica copriva la data.
  const off = day.closedHours || nobody ? [] : day.offOps || [];
  const offTip = off.length ? `${t('Non in turno', 'Not on shift')}: ${off.map((o) => `${o.first_name} (${shiftText(o.shift, t)})`).join(', ')}` : '';
  return (
    // `contain: inline-size`: i nomi delle sotto-colonne (su una riga sola) non
    // allargano il giorno; con i giorni stretti la testata restava più larga
    // del corpo e la settimana non stava nello schermo
    <div style={{ flex: '1 0 ' + width + 'px', minWidth: 0, contain: 'inline-size', position: 'relative', borderLeft: WEEK_DAY_BORDER, background: isToday ? WEEK_TODAY_BG : 'transparent', boxShadow: isTargetDay ? 'inset 0 -2px 0 var(--ink)' : 'none', transition: 'box-shadow 100ms' }}>
      {/* con gli importi accesi, al passaggio la scheda dei soldi del giorno
          (dice anche «Clic: apri il giorno»); senza, il suggerimento */}
      <button onClick={() => onOpenDay(day.date)} title={onMoney ? undefined : t('Apri il giorno', 'Open the day')}
        onMouseEnter={onMoney ? (e) => onMoney(day.date, e.currentTarget.getBoundingClientRect()) : undefined}
        onMouseLeave={onMoney ? () => onMoneyLeave && onMoneyLeave() : undefined}
        style={{ display: 'block', width: '100%', textAlign: 'center', padding: '6px 4px 4px', background: 'transparent', border: 'none', cursor: 'pointer' }}>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span style={{ fontSize: 11, fontWeight: 700, color: isToday ? 'var(--clay-ink)' : 'var(--muted)' }}>{t(DOW_IT[index], DOW_EN[index])}</span>
          <span className="t-num" style={{ fontSize: 14, color: isToday ? '#fff' : 'var(--ink)', background: isToday ? 'var(--clay)' : 'transparent', width: 24, height: 24, borderRadius: 99, display: 'grid', placeItems: 'center' }}>{num}</span>
        </div>
        {/* conteggio e pallini degli stati sulla stessa riga: prima erano due righe */}
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 6, marginTop: 2, flexWrap: 'wrap', minHeight: 13 }}>
          <span className="t-sm tabnum" style={{ color: 'var(--muted-2)', fontSize: 10 }}>
            {day.count ? `${day.count}${showRevenue ? ' · ' + fmtMoney(rev, lang) : ''}` : day.closedHours ? t('Chiuso', 'Closed') : nobody ? t('Nessuna in turno', 'Nobody on shift') : t('Libero', 'Free')}
          </span>
          {statuses.map(([st, n]) => {
            const sm = statusMeta(st, t);
            return (
              <span key={st} title={sm.label} style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                <span style={{ width: 6, height: 6, borderRadius: 99, background: sm.color }} />
                <span className="tabnum" style={{ fontSize: 9.5, fontWeight: 700, color: 'var(--muted)' }}>{n}</span>
              </span>
            );
          })}
        </div>
      </button>
      {/* quante colonne mancano perché a riposo: senza, una collega sparita
          sembrava un errore; passandoci sopra si legge chi e perché */}
      {off.length > 0 && (
        <span data-off-ops={off.length} aria-label={offTip}
          onMouseEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setOpTip({ name: offTip, x: r.left + r.width / 2, y: r.bottom + 6 }); }}
          onMouseLeave={() => setOpTip(null)}
          style={{ position: 'absolute', top: 5, right: 6, display: 'inline-flex', alignItems: 'center', gap: 2, fontSize: 10, fontWeight: 700, color: 'var(--muted-2)', cursor: 'default' }}>
          <Icon name="moon" size={11} color="var(--muted-2)" />{off.length}
        </span>
      )}
      {/* Testate delle sotto-colonne: striscia colorata in alto, stessa tinta
          dei blocchi, larghe come la loro colonna (`weight`). Stretta, la
          testata dice le iniziali, e sotto i 16 px solo il colore (CSS
          .dk-wsub): «Gi…» non diceva chi fosse. Chi quel giorno non lavora
          (riposo, ferie) ha il nome spento; passandoci sopra si legge il
          turno, o il motivo. */}
      {day.dayOps.length > 0 && (
        <div style={{ display: 'flex' }}>
          {day.dayOps.map((o, k) => {
            // una disattivata ha il suo nome, e al passaggio si legge che non è più in team
            const name = `${o.first_name} ${o.last_name || ''}`.trim();
            const full = o.inactive && !o.unknown ? `${name} (${t('non più in team', 'no longer on the team')})` : name;
            const shift = shiftText(o.shift, t);
            const tip = shift ? `${full} · ${shift}` : full;
            const resting = !!o.shift && !o.shift.windows.length;
            const ink = resting ? 'var(--muted-2)' : 'var(--ink)';
            const canOpen = !!onOpenOpDay && !o.inactive && !o.unknown;
            const openDay = canOpen ? (e) => { const r = e.currentTarget.getBoundingClientRect(); setOpTip(null); onOpenOpDay({ opId: o.id, name, date: day.date, x: r.left, y: r.bottom + 8 }); } : undefined;
            return (
              <div key={o.id} className="dk-wsub" title={tip} data-resting={resting ? '' : undefined} onClick={openDay} onMouseEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setOpTip({ name: tip, x: r.left + r.width / 2, y: r.bottom + 6 }); }} onMouseLeave={() => setOpTip(null)} style={{ flex: `${o.weight || 1} 1 0`, minWidth: 0, padding: '3px 0 4px', textAlign: 'center', borderLeft: k ? '1px solid var(--hair-2)' : 'none', borderTop: `3px solid ${resting ? `color-mix(in srgb, ${colorOf(o.id)} 40%, var(--paper))` : colorOf(o.id)}`, cursor: canOpen ? 'pointer' : 'default', background: opColumnTint(colorOf(o.id), 'var(--paper)'), transition: 'flex-grow 200ms var(--ease)' }}>
                <div className="dk-wsub__name" style={{ fontSize: 10, fontWeight: 700, color: ink, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', padding: '0 2px' }}>{opDisplay(o.first_name, o.last_name, opFirsts)}</div>
                <div className="dk-wsub__ini" style={{ fontSize: 9.5, fontWeight: 800, color: ink, whiteSpace: 'nowrap', overflow: 'hidden' }}>{initialsOf(name)}</div>
              </div>
            );
          })}
        </div>
      )}
      {/* il bordo destro del giorno si trascina: giorni e sotto-colonne più
          larghi o più stretti; doppio clic: la settimana intera in vista */}
      {grip && (
        <div className="dk-colgrip" role="separator" aria-orientation="vertical"
          title={t('Trascina per allargare o stringere i giorni · doppio clic: tutta la settimana in vista', 'Drag to widen or narrow the days · double-click: fit the whole week')}
          style={{ right: last ? 0 : -5, top: 0 }} {...grip} />
      )}
    </div>
  );
}
