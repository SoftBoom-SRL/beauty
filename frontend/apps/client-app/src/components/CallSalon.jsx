// CallSalon.jsx — quello che dall'app non si può fare: perché, e il telefono del salone.
import { Icon } from '@youty/shared';

/** Il riquadro rosso col motivo (`children`) e, se il salone ha un numero, il
 *  pulsante per chiamarlo: quello della sede della visita (`appt`) se la dice. */
export function CallSalon({ appt, brand, t, children, style }) {
  const phone = appt?.location?.phone || brand.phone;
  return (
    <div role="status" style={{ display: 'flex', flexDirection: 'column', gap: 12, padding: 15, borderRadius: 'var(--r-md)', background: 'var(--danger-tint)', border: '1.5px solid var(--danger)', ...style }}>
      <div style={{ display: 'flex', gap: 10 }}>
        <Icon name="alert" size={18} color="var(--danger)" />
        <div style={{ fontSize: 13.5, lineHeight: 1.5, color: 'var(--ink-2)', flex: 1 }}>{children}</div>
      </div>
      {phone && (
        <a href={`tel:${phone}`} className="btn btn--brand press" style={{ textDecoration: 'none' }}>
          <Icon name="phone" size={16} color="var(--brand-on)" />{t('Chiama il salone', 'Call the salon')}
        </a>
      )}
    </div>
  );
}
