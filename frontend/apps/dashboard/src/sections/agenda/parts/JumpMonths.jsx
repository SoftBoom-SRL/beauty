// JumpMonths — anno, dodici mesi e un calendario piccolo del mese scelto, nel
// selettore sotto il titolo della barra. Scegliere un mese lo mostra in piccolo
// (con le frecce si passa da dicembre a gennaio dell'anno dopo) invece di
// saltare subito alla vista mensile: prima non si poteva sfogliare, e il clic
// apriva direttamente un'altra vista. Il salto vero è sul giorno o su
// «Apri il mese».
import React, { useState } from 'react';
import { Icon, toDateStr, todayStr } from '@youty/shared';
import { DOW_IT, DOW_EN } from '../lib.js';
import { monthGrid } from '../monthLib.js';

export default function JumpMonths({ t, MONTHS, curM, curY, onMonth, onDate }) {
  const [shown, setShown] = useState({ m: curM, y: curY });
  const go = (delta) => {
    const d = new Date(shown.y, shown.m + delta, 1);
    setShown({ m: d.getMonth(), y: d.getFullYear() });
  };
  const grid = monthGrid(toDateStr(new Date(shown.y, shown.m, 1)));
  const today = todayStr();
  const btn = { width: 28, height: 28, borderRadius: 8 };
  return (
    <React.Fragment>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
        <button className="dk-iconbtn" style={btn} onClick={() => setShown((s) => ({ ...s, y: s.y - 1 }))} aria-label={t('Anno precedente', 'Previous year')}><Icon name="chevL" size={14} /></button>
        <span style={{ fontWeight: 700, fontSize: 14 }}>{shown.y}</span>
        <button className="dk-iconbtn" style={btn} onClick={() => setShown((s) => ({ ...s, y: s.y + 1 }))} aria-label={t('Anno successivo', 'Next year')}><Icon name="chevR" size={14} /></button>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 6, marginBottom: 12 }}>
        {MONTHS.map((mo, mi) => {
          const on = mi === shown.m;
          return (
            <button key={mi} onClick={() => setShown((s) => ({ ...s, m: mi }))} style={{ padding: '8px 4px', borderRadius: 8, fontSize: 12.5, fontWeight: 600, cursor: 'pointer', border: '1px solid ' + (on ? 'var(--clay)' : 'var(--hair)'), background: on ? 'var(--clay)' : 'var(--surface)', color: on ? '#fff' : 'var(--ink-2)' }}>{mo.slice(0, 3)}</button>
          );
        })}
      </div>
      <div style={{ borderTop: '1px solid var(--hair)', paddingTop: 10, marginBottom: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
          <button className="dk-iconbtn" style={btn} onClick={() => go(-1)} aria-label={t('Mese precedente', 'Previous month')}><Icon name="chevL" size={14} /></button>
          <span style={{ fontWeight: 700, fontSize: 13 }}>{MONTHS[shown.m]} {shown.y}</span>
          <button className="dk-iconbtn" style={btn} onClick={() => go(1)} aria-label={t('Mese successivo', 'Next month')}><Icon name="chevR" size={14} /></button>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(7,1fr)', gap: 2, textAlign: 'center' }}>
          {DOW_IT.map((d, i) => <span key={d} className="t-meta" style={{ fontSize: 10.5 }}>{t(d, DOW_EN[i]).slice(0, 2)}</span>)}
          {grid.weeks.flat().map((iso) => {
            const inMonth = Number(iso.slice(5, 7)) - 1 === shown.m;
            const isToday = iso === today;
            return (
              <button key={iso} onClick={() => onDate(iso)} style={{ padding: '5px 0', borderRadius: 6, fontSize: 12, cursor: 'pointer', border: '1px solid ' + (isToday ? 'var(--clay)' : 'transparent'), background: 'transparent', color: inMonth ? 'var(--ink-2)' : 'var(--faint)', fontWeight: isToday ? 700 : 500 }}>{Number(iso.slice(8, 10))}</button>
            );
          })}
        </div>
        <button className="dk-agbtn dk-agbtn--quiet" style={{ marginTop: 8, width: '100%', justifyContent: 'center' }} onClick={() => onMonth(shown.m, shown.y)}>{t('Apri il mese', 'Open the month')}</button>
      </div>
    </React.Fragment>
  );
}
