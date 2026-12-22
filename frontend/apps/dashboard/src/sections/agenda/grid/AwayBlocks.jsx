// AwayBlocks — quando l'operatrice della colonna è impegnata in un'altra sede,
// in vista giorno e in settimana. La visita non si vede (è di quella sede, e
// chi non la vede non legge nemmeno il nome della sede), ma si vede che lei
// non c'è: la colonna bianca invitava a prenotarla due volte alla stessa ora
// (09-02 della revisione del 22/12/2026). Come il fuori turno (ClosedHours),
// più fitto e largo quanto la colonna: se sopra c'è una visita incastrata, ai
// lati si vede ancora. Non intercetta il puntatore: il clic passa sotto, e il
// menu dello slot dice fino a quando (explainSlot).
// Senza hook: nei test fa parte di DayGrid e WeekView.
import { timeLabel } from '@youty/shared';
import { awayPlace, hmToMin } from '../lib.js';

/** `away` = gli `elsewhere` della riga (giorno) o della sotto-colonna
 *  (settimana: la colonna è stretta, la scritta va per lungo ed è solo il nome
 *  della sede). */
export default function AwayBlocks({ away, g0, pxm, t, vertical = false }) {
  return (away || []).map((b) => {
    const from = hmToMin(b.start), h = (hmToMin(b.end) - from) * pxm;
    return (
      <div key={'away' + b.start} data-away={b.start}
        style={{
          position: 'absolute', left: 0, right: 0, top: (from - g0) * pxm, height: h,
          background: 'repeating-linear-gradient(135deg, rgba(17,24,39,0.16) 0 1.5px, transparent 1.5px 6px), rgba(17,24,39,0.07)',
          boxShadow: 'inset 0 1px 0 rgba(17,24,39,0.18), inset 0 -1px 0 rgba(17,24,39,0.18)',
          pointerEvents: 'none', overflow: 'hidden', zIndex: 1,
        }}>
        {h > (vertical ? 46 : 18) && (
          <span className={'dk-closed-label' + (vertical ? ' dk-closed-label--v' : '')} style={{ top: '50%', transform: 'translateY(-50%)', color: 'var(--ink-2)' }}>
            {vertical ? b.location || awayPlace(b, t) : `${awayPlace(b, t)} · ${timeLabel(from)}–${timeLabel(hmToMin(b.end))}`}
          </span>
        )}
      </div>
    );
  });
}
