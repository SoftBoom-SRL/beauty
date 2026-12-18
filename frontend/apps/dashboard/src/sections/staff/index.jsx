// Staff section — operator grid + per-operator page (port of prototype DkStaff/DkStaffPage).
// In cima la scelta fra le schede delle operatrici e «Turni del team»
// (TeamRoster). Dalla vista dei turni la scheda si apre sui turni; dentro la
// scheda si passa da un'operatrice all'altra senza tornare all'elenco.
import { useEffect, useState } from 'react';
import { useDash } from '../../ctx.jsx';
import SubTabs from '../../ui/SubTabs.jsx';
import StaffGrid from './StaffGrid.jsx';
import StaffPage from './StaffPage.jsx';
import TeamRoster from './TeamRoster.jsx';
import { staffShiftsIdOf } from './lib.js';

export default function StaffSection() {
  const { t, deepLink, setDeepLink } = useDash();
  const [openId, setOpenId] = useState(null);
  const [view, setView] = useState('cards');     // 'cards' | 'roster'
  const [tab, setTab] = useState(null);          // linguetta con cui aprire la scheda
  /* Dall'agenda («Turni settimanali e assenze in Staff» nel pannello
   * dell'orario del giorno): la scheda di quell'operatrice, sui turni. */
  useEffect(() => {
    const id = staffShiftsIdOf(deepLink);
    if (id == null) return;
    setDeepLink(null);
    setTab('turni');
    setOpenId(id);
  }, [deepLink, setDeepLink]);
  if (openId != null) return <StaffPage id={openId} initialTab={tab} onBack={() => setOpenId(null)} onSwitch={setOpenId} />;
  const top = (
    <SubTabs value={view} onChange={setView}
      tabs={[['cards', t('Operatrici', 'Stylists')], ['roster', t('Turni del team', 'Team shifts')]]} />
  );
  const open = (id, onTab = null) => { setTab(onTab); setOpenId(id); };
  return view === 'roster'
    ? <TeamRoster top={top} onOpen={(id) => open(id, 'turni')} />
    : <StaffGrid top={top} onOpen={(id) => open(id)} />;
}
