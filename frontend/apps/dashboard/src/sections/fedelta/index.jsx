// fedelta/index.jsx — Promozioni section: Coupon / Fedeltà / Gift card / Exclusive Card sub-tabs.
// Ported from prototype desktop-fedelta.jsx (DkFedelta) with real marketing API calls.
import { useDash } from '../../ctx.jsx';
import { sectionTabs } from '../../app/sections.js';
import SubTabs from '../../ui/SubTabs.jsx';
import CouponSub from './CouponSub.jsx';
import LoyaltySub from './LoyaltySub.jsx';
import GiftSub from './GiftSub.jsx';
import ExclusiveSub from './ExclusiveSub.jsx';

export default function FedeltaSection() {
  const { t, subTab, setSubTab } = useDash();
  const sub = subTab || 'coupon';
  return (
    <div className="dk-page" style={{ maxWidth: 1120 }}>
      <SubTabs tabs={sectionTabs('fedelta', t)} value={sub} onChange={setSubTab} />
      {sub === 'coupon' ? <CouponSub /> : sub === 'fedelta' ? <LoyaltySub /> : sub === 'exclusive' ? <ExclusiveSub /> : <GiftSub />}
    </div>
  );
}
