// Lo zip del plugin servito dalla dashboard (public/plugin/) va rigenerato a ogni
// cambio del plugin con `python3 tools/plugin_zip.py`: qui si controlla che la
// versione pubblicata sia quella del manifest in plugin/.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

const here = (p) => new URL(p, import.meta.url);

test('lo zip del plugin pubblicato è della stessa versione del plugin', () => {
  const manifest = JSON.parse(readFileSync(here('../../../../plugin/manifest.json'), 'utf8'));
  const published = JSON.parse(readFileSync(here('../public/plugin/version.json'), 'utf8'));
  assert.equal(published.version, manifest.version, 'rilancia python3 tools/plugin_zip.py');
  assert.ok(existsSync(here(`../public${published.file}`)));
  assert.doesNotMatch(manifest.name + manifest.description, /treatwell/i);
});
