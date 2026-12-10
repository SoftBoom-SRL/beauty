// JumpPopover — il selettore di mese e data sotto il titolo della barra:
// l'anno, i dodici mesi, il mese in piccolo e «Vai a una data». Senza hook: i test lo aprono
// chiamandolo come una funzione.
import React from 'react';
import { plausibleDate } from '../lib.js';
import JumpMonths from './JumpMonths.jsx';

/* ---- month/date jump popover ---- */
export default function JumpPopover({ t, MONTHS, curM, curY, onClose, onMonth, onDate }) {
  return (
    <React.Fragment>
      <div onClick={onClose} style={{ position: 'fixed', inset: 0, zIndex: 40 }} />
      <div className="dk-card" style={{ position: 'absolute', top: 'calc(100% + 6px)', left: 0, zIndex: 41, padding: 12, width: 280, boxShadow: 'var(--sh-pop)' }}>
        <JumpMonths t={t} MONTHS={MONTHS} curM={curM} curY={curY} onMonth={onMonth} onDate={onDate} />
        <div style={{ borderTop: '1px solid var(--hair)', paddingTop: 10 }}>
          <div className="t-meta" style={{ marginBottom: 6 }}>{t('Vai a una data', 'Jump to a date')}</div>
          {/* Si salta solo con una data piena: scrivendo l'anno a tastiera il
              primo tasto dava «0002» e l'agenda finiva nel 1902. */}
          <input type="date" onChange={(e) => { if (plausibleDate(e.target.value)) onDate(e.target.value); }} style={{ width: '100%', border: '1px solid var(--hair)', borderRadius: 9, outline: 'none', fontSize: 13.5, padding: '8px 10px', fontFamily: 'var(--sans)', background: 'var(--surface)', boxSizing: 'border-box' }} />
        </div>
      </div>
    </React.Fragment>
  );
}
