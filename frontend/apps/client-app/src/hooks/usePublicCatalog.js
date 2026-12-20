// usePublicCatalog.js — listino, operatrici e sedi pubblici del salone.
import { getPublicLocations, getPublicOperators, getPublicServices } from '../api/client.js';
import { useApiData } from './useApiData.js';

/* I dati di una sede valgono solo per quella: cambiata la sede, finché non
 * arrivano quelli nuovi si torna a «in caricamento» (null) invece di mostrare
 * per un attimo prezzi e operatrici dell'altra. */
function useForLocation(load, slug, locationId) {
  const { data, error } = useApiData(
    () => load(slug, locationId).then((value) => ({ value, locationId })), [slug, locationId],
  );
  return { value: data && data.locationId === locationId ? data.value : null, error };
}

/** Fetch the public price list (categories with services); `locationId`: la
 *  sede scelta nella prenotazione (null = la chiamata di sempre). */
export function usePublicServices(slug, locationId = null) {
  const { value: cats, error } = useForLocation(getPublicServices, slug, locationId);
  return { cats, error };
}

/** Fetch the public list of active operators (stylist picker in booking). */
export function usePublicOperators(slug, locationId = null) {
  const { value: operators, error } = useForLocation(getPublicOperators, slug, locationId);
  return { operators, error };
}

/** Le sedi del salone (null finché non arrivano). */
export function usePublicLocations(slug) {
  const { data: locations, error } = useApiData(() => getPublicLocations(slug), [slug]);
  return { locations, error };
}
