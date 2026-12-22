// ConflictBox.jsx — «queste visite restano fuori: salvo lo stesso?».
//
// Un orario nuovo o un'assenza che lasciano scoperte visite già prenotate: il
// server risponde 409 dicendo quali, e qui si decide. «Salva comunque» rimanda
// la stessa richiesta con `force`; le visite restano in agenda, da spostare a
// mano. Sta dentro il pannello che si stava compilando, al posto dei suoi
// pulsanti: l'orario di un giorno in agenda, le assenze nello Staff.
import { Icon } from '@youty/shared';

export default function ConflictBox({ msg, onCancel, onConfirm, busy = false, t, style = null }) {
  // larghi quanto il loro testo: nei pannelli stretti a metà per uno «Salva comunque» usciva dal pulsante
  const btn = { flex: '1 1 auto', minWidth: 0, height: 36, padding: '0 8px', boxSizing: 'border-box' };
  return (
    <div role="alert" style={{ padding: '10px 11px', borderRadius: 10, border: '1px solid var(--warn)', background: 'var(--warn-tint)', ...style }}>
      <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start', color: 'var(--warn)', fontSize: 12.5, fontWeight: 700 }}>
        <Icon name="alert" size={14} color="currentColor" /><span>{msg}</span>
      </div>
      <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
        <button type="button" className="dk-btn dk-btn--ghost" style={btn} onClick={onCancel} disabled={busy}>{t('Annulla', 'Cancel')}</button>
        <button type="button" className="dk-btn dk-btn--clay" style={btn} onClick={onConfirm} disabled={busy}>{t('Salva comunque', 'Save anyway')}</button>
      </div>
    </div>
  );
}
