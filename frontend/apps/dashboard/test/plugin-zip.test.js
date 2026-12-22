// Lo zip del plugin servito dalla dashboard (public/plugin/) va rigenerato a ogni
// cambio del plugin con `python3 tools/plugin_zip.py`: qui si controlla che la
// versione pubblicata sia quella del manifest in plugin/, e che dentro lo zip ci
// siano proprio i file di adesso. Con la sola versione, una correzione fatta dopo
// l'ultimo zip restava nel repository e nei saloni non arrivava mai.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { crc32 } from 'node:zlib';

const here = (p) => new URL(p, import.meta.url);
const plugin = fileURLToPath(here('../../../../plugin/'));
const published = JSON.parse(readFileSync(here('../public/plugin/version.json'), 'utf8'));

/** I file di uno zip, ognuno con la sua impronta: sono scritti nell'indice in fondo all'archivio. */
function listed(zip) {
  const files = {};
  const end = zip.lastIndexOf('PK\x05\x06', undefined, 'latin1');
  let at = zip.readUInt32LE(end + 16);
  for (let left = zip.readUInt16LE(end + 10); left > 0; left -= 1) {
    const [name, extra, comment] = [28, 30, 32].map((field) => zip.readUInt16LE(at + field));
    files[zip.toString('utf8', at + 46, at + 46 + name)] = zip.readUInt32LE(at + 16);
    at += 46 + name + extra + comment;
  }
  return files;
}

test('lo zip del plugin pubblicato è della stessa versione del plugin', () => {
  const manifest = JSON.parse(readFileSync(join(plugin, 'manifest.json'), 'utf8'));
  assert.equal(published.version, manifest.version, 'rilancia python3 tools/plugin_zip.py');
  assert.doesNotMatch(manifest.name + manifest.description, /treatwell/i);
});

test('dentro lo zip ci sono i file del plugin come sono adesso', () => {
  const now = {};
  for (const entry of readdirSync(plugin, { recursive: true, withFileTypes: true })) {
    const path = join(entry.parentPath, entry.name);
    const name = relative(plugin, path).replaceAll('\\', '/');
    if (entry.isFile() && !name.startsWith('test/') && entry.name !== '.DS_Store') now[`${published.folder}/${name}`] = crc32(readFileSync(path));
  }
  assert.deepEqual(listed(readFileSync(here(`../public${published.file}`))), now, 'rilancia python3 tools/plugin_zip.py');
});
