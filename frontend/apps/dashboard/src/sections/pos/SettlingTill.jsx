// SettlingTill.jsx — sotto il pagamento di un saldo, quando il conto è di
// un'altra sede: in quale cassa entra il denaro (DuesBanner, HistoryTab). Senza,
// chi salda da Centro un conto di Nord lo cercherebbe poi nella cassa di Nord.
// Niente se il conto è della sede che incassa, o con una sede sola.
import { locationName } from '../../app/locationAccess.js';
import { dueLocationNames } from './history.js';

export default function SettlingTill({ sales, salon, cashLocation, t }) {
  const till = locationName(salon, cashLocation?.location_id);
  if (!till || !dueLocationNames(sales, salon, cashLocation.location_id).length) return null;
  return (
    <div className="t-sm" style={{ color: 'var(--ink-2)', marginTop: 8 }}>
      {t(`Il conto è di un'altra sede: il saldo entra nella cassa di ${till}`, `The bill belongs to another location: the balance goes into the ${till} till`)}
    </div>
  );
}
