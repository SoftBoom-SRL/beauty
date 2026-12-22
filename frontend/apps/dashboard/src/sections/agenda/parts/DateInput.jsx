// DateInput — il campo «giorno» dei pannelli dell'agenda e di «Vai a una data»:
// dice un giorno (`onPick`) solo quando è una data piena, e non prima di `min`.
// Scrivendo l'anno a tastiera il browser passa per 0002, 0020 e 0202, date
// valide per lui: l'agenda dietro al pannello saltava a «Dic 1902», vuota, con
// «Data non valida» a ogni cifra (09-15 della revisione del 22/12/2026).
// Quello che si sta scrivendo resta nel campo; uscendo, se non è un giorno,
// torna quello di prima.
import { useState } from 'react';
import { plausibleDate } from '../lib.js';

export default function DateInput({ value = '', min, onPick, ...rest }) {
  const [draft, setDraft] = useState(null);   // ciò che si sta scrivendo, finché non è un giorno
  const change = (e) => {
    const day = e.target.value;
    // `min` nel campo è solo un segno: da tastiera si va anche prima
    const ok = plausibleDate(day) && (!min || day >= min);
    setDraft(ok ? null : day);
    if (ok && day !== value) onPick(day);
  };
  return <input type="date" {...rest} value={draft ?? value} min={min} onChange={change} onBlur={() => setDraft(null)} />;
}
