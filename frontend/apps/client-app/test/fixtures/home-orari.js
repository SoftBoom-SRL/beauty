// La Home con il suo `forgetHomeLocations`, nello stesso bundle: le sedi per
// gli orari si leggono una volta per apertura dell'app, e ogni prova di
// orari-sede.test.js riparte da un'app appena aperta.
export { default } from '../../src/screens/Home.jsx';
export { forgetHomeLocations } from '../../src/hooks/useHomeLocations.js';
