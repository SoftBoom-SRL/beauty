// OperatorHeaderCell — la testata di una colonna in vista giorno: avatar col
// pallino del turno, nome (disambiguato fra omonime), appuntamenti e incasso
// del giorno, bottone e selettore del colore dell'operatrice (il bottone
// compare al passaggio del mouse, vedi .dk-ophead in agenda.css).
// Senza hook: nei test fa parte di DayGrid (grid-harness, `expand`).
import React from 'react';
import { Avatar, Icon } from '@youty/shared';
import HexInput from '../../../ui/HexInput.jsx';
import ColorWheel from '../../../ui/ColorWheel.jsx';
import { COLW, apptRevenue, firstName, fmtMoney, initialsOf, lastName, opColumnTint, opDisplay } from '../lib.js';

/** `col`: il colore dell'operatrice; `isTarget`: la colonna d'arrivo del
 *  trascinamento; `picker`: l'operatrice col selettore del colore aperto;
 *  `colW`: la larghezza minima della colonna (zoom di lato); `grip`: i
 *  gestori della maniglia sul bordo destro (useGridWidth), o null.
 *  `onOpenDay({ x, y })`: avatar e nome aprono «Orario di questo giorno»
 *  (solo a chi ha il permesso «team»; null = la testata resta com'era). */
export default function OperatorHeaderCell({ row, col, isTarget, opFirsts, showRevenue, t, lang, picker, setPicker, setOpColor, opPalette, colW = COLW, grip = null, last = false, onOpenDay = null }) {
  const o = row.operator;
  const dayProps = onOpenDay ? {
    role: 'button', tabIndex: 0, 'data-open-day': '',
    title: t('Orario di questo giorno', 'Hours for this day'),
    onClick: (e) => { const r = e.currentTarget.getBoundingClientRect(); onOpenDay({ x: r.left, y: r.bottom + 8 }); },
    onKeyDown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); const r = e.currentTarget.getBoundingClientRect(); onOpenDay({ x: r.left, y: r.bottom + 8 }); } },
  } : {};
  const cnt = row.appointments.length;
  const rev = apptRevenue(row.appointments);   // il no-show non entra, come nel mese
  const onShift = (row.windows || []).length > 0;
  /* Testata bassa (44 px, prima 63) e colore in una striscia: riempita del
   * colore pieno dell'operatrice (indaco, ambra…) il nome si leggeva a
   * fatica e la fila delle testate era la cosa più rumorosa dello schermo. */
  return (
    <div className="dk-ophead" title={o.name + (onShift ? ' · ' + t('turno', 'shift') + ' ' + (row.windows || []).map(([a, b]) => `${a}–${b}`).join(', ') : ' · ' + t('non in turno', 'not on shift'))} style={{ flex: '1 0 ' + colW + 'px', height: 44, boxSizing: 'border-box', padding: '0 6px 0 9px', display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, borderRadius: '10px 10px 0 0', background: opColumnTint(col, 'var(--surface)'), boxShadow: `inset 0 3px 0 ${col}`, position: 'relative', outline: isTarget ? '2px solid var(--ink)' : 'none', outlineOffset: -2, transition: 'outline 100ms', opacity: onShift ? 1 : 0.7 }}>
      {/* Avatar, nome, numeri e pennello in una riga a sé: è lei che si
          adatta alla larghezza (.dk-ophead__row in agenda.css) e il suo
          contenuto non allarga la colonna. Il selettore del colore e la
          maniglia restano fuori: la riga è un contenitore, e il velo fisso
          del selettore non deve restarci chiuso dentro. La maniglia sta a
          cavallo dello spazio fra due colonne; l'ultima dentro la testata,
          o sporgendo faceva scorrere di lato anche con tutte in vista. */}
      <div className="dk-ophead__row">
      <div {...dayProps} style={{ position: 'relative', flexShrink: 0, cursor: onOpenDay ? 'pointer' : undefined }}>
        <Avatar initials={initialsOf(o.name)} size={26} color={col} ring />
        <span title={onShift ? t('In turno', 'On shift') : t('Non in turno', 'Off today')} style={{ position: 'absolute', bottom: -1, right: -1, width: 9, height: 9, borderRadius: 99, background: onShift ? 'var(--ok)' : 'var(--faint)', border: '2px solid var(--surface)' }} />
      </div>
      <div className="dk-ophead__text" {...dayProps} style={{ minWidth: 0, flex: 1, lineHeight: 1.15, cursor: onOpenDay ? 'pointer' : undefined }}>
        <div title={o.name} style={{ fontWeight: 700, fontSize: 14, whiteSpace: 'nowrap', color: 'var(--ink)', letterSpacing: '-0.01em', overflow: 'hidden', textOverflow: 'ellipsis' }}>{opDisplay(firstName(o.name), lastName(o.name), opFirsts)}</div>
        <div className="tabnum dk-ophead__meta" style={{ color: 'var(--muted)', fontSize: 11, fontWeight: 500, marginTop: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {onShift || cnt
            ? `${t(`${cnt} app.`, `${cnt} appt`)}${showRevenue ? ' · ' + fmtMoney(rev, lang) : ''}`
            : t('Non in turno', 'Off today')}
        </div>
      </div>
      <button className="dk-ophead__pal" onClick={() => setPicker(picker === o.id ? null : o.id)} aria-expanded={picker === o.id} title={t('Cambia colore', 'Change colour')} aria-label={t('Cambia colore', 'Change colour')} style={{ width: 24, height: 24, borderRadius: 7, flexShrink: 0, cursor: 'pointer', display: 'grid', placeItems: 'center', border: 'none', background: 'transparent' }}>
        <Icon name="palette" size={14} color="var(--muted)" />
      </button>
      </div>
      {picker === o.id && <OpColorPicker opId={o.id} col={col} t={t} setOpColor={setOpColor} setPicker={setPicker} opPalette={opPalette} />}
      {/* il bordo destro si trascina: tutte le colonne più larghe o più
          strette, come in un foglio di calcolo; doppio clic: tutte in vista */}
      {grip && (
        <div className="dk-colgrip" role="separator" aria-orientation="vertical"
          title={t('Trascina per allargare o stringere le colonne · doppio clic: tutte in vista', 'Drag to widen or narrow the columns · double-click: fit them all')}
          style={{ right: last ? 0 : -7 }} {...grip} />
      )}
    </div>
  );
}

/* ---- selettore del colore: campo esadecimale, tavolozza e ruota libera ---- */
function OpColorPicker({ opId, col, t, setOpColor, setPicker, opPalette }) {
  return (
    <React.Fragment>
      <div onClick={() => setPicker(null)} style={{ position: 'fixed', inset: 0, zIndex: 60 }} />
      <div className="dk-card" style={{ position: 'absolute', top: 'calc(100% + 6px)', right: 6, zIndex: 61, padding: 12, boxShadow: 'var(--sh-pop)', width: 300, boxSizing: 'border-box' }}>
        <div className="t-meta" style={{ marginBottom: 8 }}>{t('Colore operatrice', 'Stylist colour')}</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
          <span style={{ width: 30, height: 30, borderRadius: 8, flexShrink: 0, border: '1px solid var(--hair)', background: col }} />
          {/* Il campo completava con zeri e salvava a ogni tasto: scrivendo
              «C9B8F2» passavano C00000, C90000… con un PATCH e un evento
              live per ogni lettera, e il campo si riempiva di zeri sotto
              le dita. HexInput scrive solo a sei cifre valide (o tre, a
              campo lasciato). */}
          <HexInput value={(col && col[0] === '#') ? col : ''} onChange={(c) => setOpColor(opId, c)} width={64} />
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(9, 1fr)', gap: 3 }}>
          {(opPalette || []).map((c) => {
            const on = (col || '').toLowerCase() === c.toLowerCase();
            return <button key={c} onClick={() => { setOpColor(opId, c); setPicker(null); }} title={c} style={{ width: 19, height: 19, borderRadius: 5, background: c, cursor: 'pointer', border: '1px solid transparent', outline: on ? '2px solid var(--ink)' : 'none', outlineOffset: 1 }} />;
          })}
        </div>
        {/* qualsiasi sfumatura; il salvataggio aspetta la mano ferma (useOperatorColors) */}
        <div style={{ marginTop: 12 }}>
          <ColorWheel value={(col && col[0] === '#') ? col : null} onChange={(c) => setOpColor(opId, c)} t={t} size={104} />
        </div>
      </div>
    </React.Fragment>
  );
}
