// UnsavedDialog — la domanda di chi va altrove con qualcosa di non salvato
// (`useLeaveGuard`). Esc e la «x» riportano dov'era, con la bozza com'era: chi
// ha premuto per sbaglio non perde niente.
import DkConfirm from './DkConfirm.jsx';

export default function UnsavedDialog({ open, message, busy, onStay, onDiscard, onSave, t }) {
  return (
    <DkConfirm
      open={open}
      danger={false}
      busy={busy}
      title={t('Modifiche non salvate', 'Unsaved changes')}
      message={message}
      onClose={onStay}
      onCancel={onDiscard}
      cancelLabel={t('Esci senza salvare', 'Leave without saving')}
      onConfirm={onSave}
      confirmLabel={busy ? t('Salvataggio…', 'Saving…') : t('Salva', 'Save')}
    />
  );
}
