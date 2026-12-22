// Shell.jsx — la cornice della dashboard: barra laterale, barra in alto, la
// sezione attiva e i contenitori globali (toast, modali, drawer).
//
// Sopra le pagine non sta niente di fisso. Nell'angolo in basso a destra c'erano
// «Torna a yourang» e il cerchio dell'assistente: su uno schermo alto 768 px
// coprivano un quarto di «Completa vendita», e chi toccava lì usciva da Beauty nel
// mezzo di un conto (APP-01 della revisione del 22/12/2026). Ora il primo è nella
// barra laterale, l'altro nella barra in alto.
import { Suspense, lazy, useState } from 'react';
import { EmptyState } from '@youty/shared';
import { useDash } from '../ctx.jsx';
import { SECTIONS } from '../sections/registry.js';
import DkModals from '../modals/DkModals.jsx';
import { DkToast, DkDrawer } from '../ui/index.js';
import Sidebar from './Sidebar.jsx';
import Topbar from './Topbar.jsx';
import ChunkErrorBoundary from './ChunkErrorBoundary.jsx';

const AnalystDrawer = lazy(() => import('../sections/insight/AnalystDrawer.jsx'));
const SIDE_CHOICE_KEY = 'dk-side-choice';   // la barra laterale scelta col bottone: '1' compressa, '0' aperta

export default function Shell() {
  const { tab, drawer, setDrawer, toastProps, t, lang, hasScope, fireToast } = useDash();

  /* Finché non la si sceglie, sotto i 1366 px (portatili piccoli, iPad in
   * orizzontale) la barra laterale parte compressa: aperta si prendeva 252 px
   * e l'agenda andava a capo o scorreva di lato. Scelta una volta, resta.
   * La scelta sta in una chiave nuova: la vecchia `dk-side-collapsed` la
   * scriveva a ogni apertura anche chi non aveva mai toccato il bottone, e
   * il suo '0' non vuol dire niente. Il suo '1' sì (una compressione voluta). */
  const [sideCollapsed, setSideCollapsed] = useState(() => {
    try {
      const v = localStorage.getItem(SIDE_CHOICE_KEY) ?? (localStorage.getItem('dk-side-collapsed') === '1' ? '1' : null);
      if (v !== null) return v === '1';
    } catch { /* ignore */ }
    return window.innerWidth < 1366;
  });
  // si salva solo la scelta fatta col bottone: il valore di partenza segue lo schermo
  const toggleSide = () => {
    const next = !sideCollapsed;
    setSideCollapsed(next);
    try { localStorage.setItem(SIDE_CHOICE_KEY, next ? '1' : '0'); } catch { /* ignore */ }
  };

  const Section = SECTIONS[tab];

  // «Chiedi a Youty» risponde a chi vede l'Analisi dati: il titolare o chi ha il
  // permesso «Analisi dati» (contratto C11)
  const openAnalyst = () => setDrawer(
    <ChunkErrorBoundary t={t} variant="inline">
      <Suspense fallback={null}>
        <AnalystDrawer t={t} lang={lang} fireToast={fireToast} onClose={() => setDrawer(null)} />
      </Suspense>
    </ChunkErrorBoundary>
  );

  return (
    <div className={'dk-root' + (sideCollapsed ? ' dk-side-collapsed' : '')}>
      <Sidebar collapsed={sideCollapsed} onToggleCollapse={toggleSide} />

      <div className="dk-main">
        <Topbar onAsk={hasScope('insights') ? openAnalyst : undefined} />
        <div className="dk-content" key={tab}>
          {/* Un chunk che non si carica (deploy nel frattempo) o un errore di
              rendering restano confinati alla sezione: prima smontavano tutto. */}
          <ChunkErrorBoundary t={t} variant="page">
            <Suspense fallback={<SectionSkeleton />}>
              {Section
                ? <Section />
                : <div className="dk-page"><EmptyState icon="sparkle" title={tab} sub="—" /></div>}
            </Suspense>
          </ChunkErrorBoundary>
        </div>
      </div>

      {/* toast, modali e drawer di tutta l'app */}
      <DkToast {...toastProps} />
      <DkModals />
      <DkDrawer open={!!drawer} onClose={() => setDrawer(null)}>{drawer}</DkDrawer>
    </div>
  );
}

function SectionSkeleton() {
  return (
    <div className="dk-page">
      <div className="skel" style={{ height: 26, width: 260, marginBottom: 18 }} />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12, marginBottom: 22 }}>
        {[...Array(3)].map((_, i) => <div key={i} className="skel" style={{ height: 90, borderRadius: 16 }} />)}
      </div>
      <div className="skel" style={{ height: 320, borderRadius: 16 }} />
    </div>
  );
}
