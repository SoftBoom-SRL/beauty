// ClientNoteCard — la nota che la cliente ha lasciato prenotando (app,
// assistente vocale). Separata dalla nota interna dello staff (NoteEditor),
// che resta com'era: questa non si modifica, è sua. Senza nota non c'è.
import { Icon } from '@youty/shared';
import { clientNoteOf } from '../../lib.js';

export default function ClientNoteCard({ appt, t }) {
  const text = clientNoteOf(appt);
  if (!text) return null;
  return (
    <div data-client-note="">
      <div className="t-meta" style={{ marginBottom: 6 }}>{t('Nota della cliente', 'Client note')}</div>
      <div className="t-sm" style={{ display: 'flex', alignItems: 'flex-start', gap: 8, whiteSpace: 'pre-wrap', color: 'var(--ink-2)', padding: '8px 12px', borderRadius: 12, background: 'var(--paper-2)', border: '1px solid var(--hair)' }}>
        <Icon name="message" size={14} color="var(--muted)" style={{ marginTop: 2, flexShrink: 0 }} />
        <span style={{ flex: 1, minWidth: 0 }}>{text}</span>
      </div>
    </div>
  );
}
