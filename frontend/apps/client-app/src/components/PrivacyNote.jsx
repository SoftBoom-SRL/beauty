// PrivacyNote.jsx — il rimando all'informativa privacy del salone, sotto i
// pulsanti che creano la scheda di una cliente nuova. Chi si registrava
// lasciava nome, telefono ed email senza che niente le dicesse dove leggere
// come vengono usati: il link c'era solo nel modulo contatti (07-13 della
// revisione del 22/12/2026). È un'informazione, non un consenso: niente
// casella da spuntare.
import { useApp } from '../ctx.jsx';

export function PrivacyNote() {
  const { t, brand } = useApp();
  return (
    <p className="t-sm" style={{ margin: 0, color: 'var(--muted)', textAlign: 'center' }}>
      {t('Registrandoti lasci i tuoi dati al salone: leggi l’', 'By signing up you share your details with the salon: read the ')}
      {/* in un'altra scheda: tornando, i campi già scritti ci sono ancora */}
      <a href={brand.privacyUrl} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--brand-ink)', fontWeight: 700 }}>
        {t('informativa privacy', 'privacy policy')}
      </a>.
    </p>
  );
}
