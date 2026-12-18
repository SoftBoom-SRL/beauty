// ui/LocationSelect.jsx — il selettore «Tutte le sedi / sede» delle viste di
// soldi, lo stesso di Analisi. Non si disegna con una sede sola (vedi
// locationFilter.js): con una sede nulla cambia.
import { Icon } from '@youty/shared';
import { chosenLocation, hasLocationChoice } from './locationFilter.js';

export default function LocationSelect({ locations, value, onChange, t, style }) {
  if (!hasLocationChoice(locations)) return null;
  return (
    <label data-location-filter style={{ display: 'flex', alignItems: 'center', gap: 8, ...style }}>
      <Icon name="mapPin" size={15} color="var(--muted)" />
      <select value={chosenLocation(locations, value) ?? ''} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
        aria-label={t('Sede', 'Location')}
        style={{ border: '1px solid var(--hair)', borderRadius: 9, outline: 'none', fontSize: 13, padding: '7px 10px', fontFamily: 'var(--sans)', background: 'var(--surface)', color: 'var(--ink)', fontWeight: 600, cursor: 'pointer', height: 36 }}>
        <option value="">{t('Tutte le sedi', 'All locations')}</option>
        {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
      </select>
    </label>
  );
}
