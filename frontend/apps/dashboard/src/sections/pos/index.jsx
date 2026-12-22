// Punto Vendita (POS) — Prodotti (counter-sale cart) + Storico (sales history).
// Le linguette (products, register, history, notes) stanno in app/sections.js.
import { Icon } from '@youty/shared';
import { useDash } from '../../ctx.jsx';
import { sectionTabs } from '../../app/sections.js';
import CartTab from './CartTab.jsx';
import HistoryTab from './HistoryTab.jsx';
import NotesTab from './NotesTab.jsx';
import RegisterTab from './RegisterTab.jsx';

const TAB_ICONS = { products: 'box', register: 'wallet', history: 'clock', notes: 'edit' };

export default function PosSection() {
  const { t, subTab, setSubTab } = useDash();
  const tab = subTab || 'products';

  return (
    <div className="dk-page" style={{ maxWidth: 1240 }}>
      <div style={{ borderBottom: '1px solid var(--hair)', display: 'flex', gap: 4, marginBottom: 18 }}>
        {sectionTabs('pos', t).map(([k, l]) => {
          const on = tab === k;
          return (
            <button key={k} onClick={() => setSubTab(k)}
              style={{ display: 'flex', alignItems: 'center', gap: 7, padding: '10px 4px', marginRight: 18, marginBottom: -1, background: 'transparent', border: 'none', borderBottom: '2px solid ' + (on ? 'var(--clay)' : 'transparent'), color: on ? 'var(--ink)' : 'var(--muted)', fontWeight: on ? 700 : 600, fontSize: 14.5, cursor: 'pointer' }}>
              <Icon name={TAB_ICONS[k]} size={17} color={on ? 'var(--clay-ink)' : 'var(--muted)'} />{l}
            </button>
          );
        })}
      </div>
      {tab === 'history' ? <HistoryTab />
        : tab === 'notes' ? <NotesTab />
        : tab === 'register' ? <RegisterTab />
        : <CartTab onGoHistory={() => setSubTab('history')} />}
    </div>
  );
}
