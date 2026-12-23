// StepLocation.jsx — con più sedi, prima dei servizi: in quale sede prenotare.
// Proposta quella dell'ultima volta (o la principale); da qui listino,
// operatrici, orari e prenotazione sono quelli della sede scelta.
import { Icon } from '@youty/shared';
import { NotLoaded } from '../../components/NotLoaded.jsx';
import { StickyCta } from '../../components/StickyCta.jsx';

export function renderLocation(p) {
  const { t, head, locations, locationsFailed, retry, location, chooseLocation, confirmLocation } = p;
  return (
    <div style={{ paddingBottom: 30, minHeight: '100%', display: 'flex', flexDirection: 'column' }}>
      {head(t('Scegli la sede', 'Choose the location'))}
      <div style={{ padding: '4px 22px' }}>
        <div className="t-body" style={{ color: 'var(--muted)', marginBottom: 18, maxWidth: 320 }}>
          {t('In quale sede vuoi venire?', 'Which location would you like to visit?')}
        </div>
        {locationsFailed ? (
          <NotLoaded what={t('le sedi', 'the locations')} onRetry={retry} t={t} />
        ) : !locations ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {Array.from({ length: 2 }).map((_, i) => <div key={i} className="skel" style={{ height: 72, borderRadius: 'var(--r-md)' }} />)}
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {locations.map((loc) => {
              const on = location?.id === loc.id;
              return (
                <button key={loc.id} className="press" onClick={() => chooseLocation(loc.id)} aria-pressed={on}
                  style={{ display: 'flex', alignItems: 'center', gap: 13, padding: 15, borderRadius: 'var(--r-md)', textAlign: 'left', border: '1.5px solid ' + (on ? 'var(--brand)' : 'var(--hair)'), background: on ? 'var(--brand-tint)' : 'var(--paper-0)' }}>
                  <div style={{ width: 40, height: 40, borderRadius: 12, flexShrink: 0, display: 'grid', placeItems: 'center', background: on ? 'var(--brand)' : 'var(--brand-tint)' }}>
                    <Icon name={on ? 'check' : 'mapPin'} size={19} color={on ? 'var(--brand-on)' : 'var(--brand-ink)'} stroke={on ? 2.6 : undefined} />
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontWeight: on ? 800 : 700, fontSize: 15.5 }}>{loc.name}</div>
                    {loc.address && <div className="t-sm" style={{ color: 'var(--muted)', marginTop: 2 }}>{loc.address}</div>}
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>
      <div style={{ flex: 1 }} />
      <StickyCta>
        <button className="btn btn--brand btn--block press" disabled={!location} style={{ opacity: location ? 1 : 0.4 }} onClick={confirmLocation}>
          {t('Continua', 'Continue')}
        </button>
      </StickyCta>
    </div>
  );
}
