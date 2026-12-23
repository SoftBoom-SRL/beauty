// LowStockBanner.jsx — il riquadro «Sotto scorta» in cima ai Prodotti: quanti
// prodotti sono sotto la scorta minima (la frase di sempre), quali, e due
// strade: vederli nella tabella o andare al riordino («Genera ordini» negli
// Ordini). Non c'è niente sotto soglia → non c'è il riquadro.
import { Icon } from '@youty/shared';
import { lowStockNames } from './alerts.js';
import { counted } from '../../ui/counted.js';

export default function LowStockBanner({ low, onShow, onReorder, t }) {
  if (!low.length) return null;
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 9, padding: '12px 16px', background: 'var(--warn-tint)', borderRadius: 12, marginBottom: 16, flexWrap: 'wrap' }}>
      <Icon name="alert" size={18} color="var(--warn)" />
      <div style={{ flex: 1, minWidth: 220 }}>
        <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ink-2)' }}>{counted(low.length, t, ['prodotto', 'product'], ['prodotti', 'products'])} {t('sotto la scorta minima · ricordati di riordinare', 'below minimum · remember to reorder')}</span>
        <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{lowStockNames(low, t)}</div>
      </div>
      <button className="dk-btn dk-btn--ghost" style={{ height: 32, fontSize: 12.5 }} onClick={onShow}>{t('Mostra', 'Show')}</button>
      <button className="dk-btn dk-btn--soft" style={{ height: 32, fontSize: 12.5 }} onClick={onReorder}><Icon name="refresh" size={14} />{t('Vai al riordino', 'Go to reorder')}</button>
    </div>
  );
}
