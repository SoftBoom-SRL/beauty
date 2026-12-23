// La testata degli schermi interni e i pulsanti in alto a destra (Utility): il titolo
// «Pacchetti & offerte» finiva sotto «IT» e «Accedi» (APP-05 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { BRAND, fakeCtx, loadScreen } from './fake-app.mjs';
import { findAll, mount, renderHook } from './load.mjs';

globalThis.window.location = { pathname: '/the-parlour', search: '' };
const { Root } = await loadScreen('src/App.jsx');
const { ClientSubHead } = await loadScreen('src/components/ClientSubHead.jsx');

/** Quanto spazio App lascia ai pulsanti, per una vista. */
function room(view, session) {
  fakeCtx({ brand: { ...BRAND, color: '#A8696E' }, view, session, toastProps: {} });
  const h = renderHook(Root);
  try {
    return findAll(h.result, (el) => el.props?.className === 'scroll')[0].props.style['--utility-room'];
  } finally { h.unmount(); }
}

test('il titolo lascia posto ai pulsanti in alto, dove ci sono', () => {
  assert.equal(room('pacchetti', null), '156px');         // «IT» e «Accedi»
  assert.equal(room('prenotazioni', { access: 'x' }), '111px');
  assert.equal(room('prenota', null), '0px');             // senza barre, tutta la riga
  fakeCtx({});
  const s = mount(ClientSubHead, { brand: BRAND, title: 'Pacchetti & offerte', onBack() {} });
  try {
    const row = findAll(s.tree, (el) => el.props?.style?.display === 'flex')[0];
    assert.equal(row.props.style.paddingRight, 'var(--utility-room, 0px)');
  } finally { s.unmount(); }
});
