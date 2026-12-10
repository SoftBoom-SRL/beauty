#!/usr/bin/env python3
"""Prepara lo zip del plugin Chrome «YouRang Collegamento Agenda» per la dashboard.

    python3 tools/plugin_zip.py

Legge `plugin/` (senza i test) e scrive in `frontend/apps/dashboard/public/plugin/`:
- `yourang-collegamento-agenda.zip`: una cartella con lo stesso nome, quella che
  il salone sceglie in Chrome («Carica estensione non pacchettizzata»);
- `version.json`: la versione dello zip. Il pannello «Collegamento agenda
  esterna» la confronta con quella del plugin installato e propone
  l'aggiornamento.

Va rilanciato a ogni cambio del plugin (e della sua versione nel manifest): il
test `apps/dashboard/test/plugin-zip.test.js` controlla che `version.json` e il
manifest dicano la stessa versione. Lo zip è deterministico (date fisse), così
rilanciarlo senza cambi non sporca il diff.
"""

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "plugin"
TARGET = ROOT / "frontend" / "apps" / "dashboard" / "public" / "plugin"
NAME = "yourang-collegamento-agenda"
FIXED_DATE = (2026, 1, 1, 0, 0, 0)


def main() -> None:
    manifest = json.loads((SOURCE / "manifest.json").read_text())
    files = sorted(
        p for p in SOURCE.rglob("*")
        if p.is_file() and "test" not in p.relative_to(SOURCE).parts and p.name != ".DS_Store"
    )
    TARGET.mkdir(parents=True, exist_ok=True)
    archive = TARGET / f"{NAME}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            info = zipfile.ZipInfo(f"{NAME}/{path.relative_to(SOURCE).as_posix()}", date_time=FIXED_DATE)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, path.read_bytes())
    (TARGET / "version.json").write_text(
        json.dumps({"version": manifest["version"], "file": f"/plugin/{NAME}.zip", "folder": NAME}, indent=2) + "\n"
    )
    print(f"{archive.relative_to(ROOT)}: versione {manifest['version']}, {len(files)} file")


if __name__ == "__main__":
    main()
