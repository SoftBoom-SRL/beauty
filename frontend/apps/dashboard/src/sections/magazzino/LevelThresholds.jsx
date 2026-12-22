// LevelThresholds.jsx — nella scheda del prodotto, con le giacenze per sede
// accese: la giacenza di ogni sede che la persona vede e la sua scorta minima
// (PUT /products/{id}/stock-levels/{sede}). Vuota = quella del prodotto: da lì
// partono gli avvisi di sotto scorta della sede.
import { useState } from 'react';
import { cleanAmount, Icon, numberField, toastApiError } from '@youty/shared';
import { productsApi } from '../../api/inventory.js';
import { STOCK_META, fmtQty } from './lib.js';
import { inputCss } from './bits.jsx';
import { levelAt, thresholdValue } from './locations.js';

export default function LevelThresholds({ prod, locations, canWrite, unit, onSaved, fireToast, t, lang }) {
  const [current, setCurrent] = useState(prod);
  const [texts, setTexts] = useState(() => Object.fromEntries(
    (locations || []).map((loc) => [loc.id, numberField(levelAt(prod, loc.id).ownMin, lang)]),
  ));
  const [busyId, setBusyId] = useState(null);

  const save = async (loc) => {
    if (busyId != null) return;
    const value = thresholdValue(texts[loc.id]);
    if (value === undefined) { fireToast({ msg: t('Scorta minima non valida', 'Invalid minimum stock'), icon: 'alert' }); return; }
    setBusyId(loc.id);
    try {
      const res = await productsApi.setLevelThreshold(prod.id, loc.id, { min_threshold: value });
      setCurrent(res);
      fireToast({ msg: t(`Scorta minima di ${loc.name} salvata`, `${loc.name} minimum stock saved`), icon: 'check' });
      onSaved();
    } catch (err) {
      toastApiError(err, fireToast, t);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div style={{ border: '1px solid var(--hair)', borderRadius: 10, overflow: 'hidden', marginBottom: 14 }}>
      <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 0.8fr 1.3fr', gap: 10, padding: '9px 14px', background: 'var(--surface-2)' }}>
        {[t('Sede', 'Location'), t('Giacenza', 'Stock'), t('Scorta minima della sede', 'Location minimum')].map((h) => <div key={h} className="t-meta">{h}</div>)}
      </div>
      {(locations || []).map((loc) => {
        const lvl = levelAt(current, loc.id);
        const st = STOCK_META[lvl.state] || STOCK_META.ok;
        // i numeri, non i testi: con «1,5» salvato il pulsante «Salva» restava lì
        const changed = thresholdValue(texts[loc.id]) !== lvl.ownMin;
        return (
          <div key={loc.id} style={{ display: 'grid', gridTemplateColumns: '1.4fr 0.8fr 1.3fr', gap: 10, padding: '9px 14px', alignItems: 'center', borderTop: '1px solid var(--hair)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
              <span title={st[lang]} style={{ width: 8, height: 8, borderRadius: 99, background: st.color, flexShrink: 0 }} />
              <span style={{ fontWeight: 600, fontSize: 13.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{loc.name}</span>
            </div>
            <div className="t-num" style={{ fontSize: 14, color: lvl.state === 'low' ? st.color : 'var(--ink)' }}>{fmtQty(lvl.qty, lang)} <span className="t-sm" style={{ color: 'var(--muted-2)' }}>{unit}</span></div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input value={texts[loc.id] ?? ''} disabled={!canWrite || busyId != null} inputMode="decimal"
                onChange={(e) => setTexts((m) => ({ ...m, [loc.id]: cleanAmount(e.target.value, lang) }))}
                placeholder={t(`del prodotto (${fmtQty(prod.min_threshold, lang)})`, `product's (${fmtQty(prod.min_threshold, lang)})`)}
                style={{ ...inputCss, height: 34, width: '100%', minWidth: 0 }} />
              {canWrite && changed && (
                <button className="dk-btn dk-btn--soft" style={{ height: 34, flexShrink: 0 }} disabled={busyId != null} onClick={() => save(loc)}>
                  <Icon name="check" size={14} />{busyId === loc.id ? t('…', '…') : t('Salva', 'Save')}
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
