// La regola di lint «ogni pulsante ha un nome» (frontend/lint/button-name.mjs):
// che cosa segnala e che cosa no. La web app sta anche qui: il suo index.html non
// deve togliere l'ingrandimento (12-09 della revisione del 22/12/2026).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

import { Linter } from 'eslint';

import buttonName from '../../../lint/button-name.mjs';

const config = {
  files: ['**/*.jsx'],
  languageOptions: { parserOptions: { ecmaFeatures: { jsx: true } } },
  plugins: { youty: { rules: { 'button-name': buttonName } } },
  rules: { 'youty/button-name': 'error' },
};
const found = (jsx) => new Linter().verify(`const x = ${jsx};`, config, 'x.jsx').map((m) => m.messageId ?? m.message);

test('un pulsante con la sola icona è senza nome', () => {
  for (const jsx of [
    '<button onClick={go}><Icon name="x" /></button>',
    '<button><span className="dot"><Icon name="x" /></span></button>',
    '<button>{open && <Icon name="x" />}</button>',
    '<button>{open ? <Icon name="up" /> : <Icon name="down" />}</button>',
    '<button>×</button>',
    '<button />',
    '<div><button className="dk-iconbtn"><svg><path d="M0 0" /></svg></button></div>',
    // un testo che c'è solo a volte: il numero dei filtri accesi, il pulsante occupato
    '<button><Icon name="filter" />{n > 0 && <span>{n}</span>}</button>',
    '<button>{busy ? <Icon name="clock" /> : label}</button>',
  ]) assert.deepEqual(found(jsx), ['unnamed'], jsx);
});

test('un interruttore vuole `label`', () => {
  assert.deepEqual(found('<Toggle on={on} onChange={set} />'), ['toggle']);
  assert.deepEqual(found('<Toggle on={on} onChange={set} label={t("Attivo", "Active")} />'), []);
});

test('con un testo, un nome o un componente che disegna da sé va bene', () => {
  for (const jsx of [
    '<button><Icon name="x" />{t("Chiudi", "Close")}</button>',
    '<button>{busy ? t("Attendi…", "Wait…") : label}</button>',
    '<button>{label || <Icon name="x" />}</button>',
    '<button aria-label={t("Chiudi", "Close")}><Icon name="x" /></button>',
    '<button title={t("Esci", "Log out")}><Icon name="x" /></button>',
    '<button {...props}><Icon name="x" /></button>',
    '<button><Icon name="x" /><span>{n}</span></button>',
    '<button><OperatorChip op={op} /></button>',
    '<button>{3}</button>',
  ]) assert.deepEqual(found(jsx), [], jsx);
});

test('un nome scritto in una lingua sola non basta', () => {
  assert.deepEqual(found('<button aria-label="Chiudi"><Icon name="x" /></button>'), ['fixed']);
  assert.deepEqual(found('<button aria-label={"Chiudi"}><Icon name="x" /></button>'), ['fixed']);
  assert.deepEqual(found('<span title="Esc" />'), ['fixed']);
  // il titolo di una finestra non è un suggerimento
  assert.deepEqual(found('<DrawerHead title="Exclusive Card" />'), []);
});

test('la web app si lascia ingrandire', () => {
  const html = readFileSync(new URL('../../../apps/client-app/index.html', import.meta.url), 'utf8');
  assert.match(html, /name="viewport"/);
  assert.doesNotMatch(html, /maximum-scale|user-scalable/);
});
