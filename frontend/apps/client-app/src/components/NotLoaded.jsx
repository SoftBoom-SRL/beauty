// NotLoaded.jsx — al posto di un elenco che non è arrivato, con «Riprova».
import { Icon } from '@youty/shared';
import { DashedEmpty } from './DashedEmpty.jsx';

/** `what`: che cosa non è arrivato, con l'articolo («i tuoi appuntamenti»).
 *  L'elenco vuoto direbbe il falso: con il server in aggiornamento la Home
 *  scriveva «Non hai appuntamenti in programma» a chi ne aveva uno il sabato
 *  (12-03 della revisione del 22/12/2026). */
export function NotLoaded({ what, onRetry, t, style }) {
  return (
    <DashedEmpty style={style}>
      <div role="alert">{t(`Non siamo riusciti a caricare ${what}.`, `We couldn’t load ${what}.`)}</div>
      <button className="press" onClick={onRetry}
        style={{ display: 'inline-flex', alignItems: 'center', gap: 7, marginTop: 12, padding: '10px 18px', borderRadius: 99, background: 'var(--brand-tint)', color: 'var(--brand-ink)', fontWeight: 700, fontSize: 13.5 }}>
        <Icon name="refresh" size={15} color="var(--brand-ink)" />{t('Riprova', 'Retry')}
      </button>
    </DashedEmpty>
  );
}
