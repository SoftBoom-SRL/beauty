// CardQr.jsx — il QR di una gift card, da leggere con il lettore della cassa o
// col telefono. Sempre scuro su bianco, col suo margine: un lettore non lo vede
// altrimenti.
import { Icon } from '@youty/shared';
import { QR_SIZE, qrPath } from '../../ui/qr.js';
import { isMaskedCode } from './meta.js';

export default function CardQr({ code, size = 68, t }) {
  const box = { width: size, height: size, flexShrink: 0, boxSizing: 'border-box', border: '1px solid var(--hair)', borderRadius: 10, display: 'grid', placeItems: 'center' };
  // codice mascherato (chi non ha marketing né cassa, C21): niente QR da usare
  if (isMaskedCode(code)) {
    return (
      <div style={{ ...box, background: 'var(--surface-2)' }} title={t('Codice visibile a chi ha i permessi marketing o vendite', 'Code visible with the marketing or sales permission')}>
        <Icon name="lock" size={Math.round(size * 0.3)} color="var(--muted-2)" />
      </div>
    );
  }
  const path = qrPath(code);
  if (!path) return <div style={{ ...box, background: 'var(--surface-2)' }}><Icon name="gift" size={Math.round(size * 0.4)} color="var(--muted-2)" /></div>;
  return (
    <svg role="img" aria-label={t(`QR del codice ${code}`, `QR of code ${code}`)} viewBox={`-3 -3 ${QR_SIZE + 6} ${QR_SIZE + 6}`} shapeRendering="crispEdges" style={{ ...box, display: 'block', background: '#fff' }}>
      <path d={path} fill="#1F1F21" />
    </svg>
  );
}
