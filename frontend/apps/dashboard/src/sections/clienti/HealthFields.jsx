// HealthFields.jsx — i campi della dichiarazione di salute, uguali nella scheda
// (ModuliTab) e alla firma (SignModal). `draft` è la bozza di @youty/shared
// (healthDraft). Se la dichiarazione è cambiata altrove mentre si scriveva lo
// dice in cima, e sotto un campo toccato da tutti e due c'è quello che è stato
// scritto di là: chi salva decide, ma lo vede. `t` è la lingua di chi legge
// (alla firma, quella della cliente).
import React from 'react';
import { Icon } from '@youty/shared';
import { healthFieldLabel, pregnancyLabel, pregnancyOptions } from './consents.js';

export default function HealthFields({ draft, onWrite, fields, t, inputStyle, placeholder, minWidth }) {
  const row = (f) => {
    const other = draft.theirs[f];
    return (
      <label key={f} style={{ display: 'block' }}>
        <div className="t-sm" style={{ fontWeight: 600, marginBottom: 4 }}>{healthFieldLabel(f, t)}</div>
        {f === 'pregnancy' ? (
          <select value={draft.form[f]} onChange={(e) => onWrite(f, e.target.value)} style={inputStyle}>
            {pregnancyOptions(t).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        ) : (
          <textarea rows={2} maxLength={2000} value={draft.form[f]} placeholder={placeholder} onChange={(e) => onWrite(f, e.target.value)} style={inputStyle} />
        )}
        {other !== undefined && (
          <div data-theirs className="t-sm" style={{ color: 'var(--warn)', fontWeight: 600, marginTop: 4, whiteSpace: 'pre-wrap' }}>
            {other
              ? t('Scritto nel frattempo', 'Written meanwhile') + ': ' + (f === 'pregnancy' ? pregnancyLabel(other, t) : other)
              : t('Nel frattempo questo campo è stato svuotato', 'Meanwhile this field was cleared')}
          </div>
        )}
      </label>
    );
  };
  return (
    <React.Fragment>
      {draft.news.length > 0 && (
        <div data-news role="status" style={{ display: 'flex', gap: 9, padding: '10px 13px', background: 'var(--warn-tint)', borderRadius: 12, marginBottom: 12 }}>
          <Icon name="alert" size={16} color="var(--warn)" style={{ marginTop: 1 }} />
          <div style={{ fontSize: 13, lineHeight: 1.45, color: 'var(--ink-2)' }}>
            {t('La dichiarazione è cambiata nel frattempo', 'The declaration has changed meanwhile')} ({draft.news.map((f) => healthFieldLabel(f, t)).join(', ')}). {t('Controllala prima di proseguire.', 'Check it before you go on.')}
          </div>
        </div>
      )}
      <div style={{ display: 'grid', gridTemplateColumns: `repeat(auto-fit, minmax(${minWidth}px, 1fr))`, gap: 10 }}>
        {fields.map(row)}
      </div>
    </React.Fragment>
  );
}
