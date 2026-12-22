// UnsavedDialog — la domanda del pannello della visita quando si va altrove con
// servizi o nota non salvati (useLeaveGuard). Esc e la «x» riportano al
// pannello con la bozza com'era: chi ha premuto per sbaglio non perde niente.
import DkConfirm from '../../../../ui/DkConfirm.jsx';

export default function UnsavedDialog({ open, name, itemsDirty, noteDirty, busy, onStay, onDiscard, onSave, t }) {
  const what = itemsDirty && noteDirty ? t(`Servizi e nota di ${name} non sono ancora salvati.`, `${name}: services and note are not saved yet.`)
    : itemsDirty ? t(`Le modifiche ai servizi di ${name} non sono ancora salvate.`, `${name}: the changes to the services are not saved yet.`)
      : t(`La nota di ${name} non è ancora salvata.`, `${name}: the note is not saved yet.`);
  return (
    <DkConfirm
      open={open}
      danger={false}
      busy={busy}
      title={t('Modifiche non salvate', 'Unsaved changes')}
      message={what}
      onClose={onStay}
      onCancel={onDiscard}
      cancelLabel={t('Esci senza salvare', 'Leave without saving')}
      onConfirm={onSave}
      confirmLabel={busy ? t('Salvataggio…', 'Saving…') : t('Salva', 'Save')}
    />
  );
}
