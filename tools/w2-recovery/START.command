#!/bin/bash
set -euo pipefail
W2_EXPORT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
W2_EXPORT_PYTHON="$(command -v python3 || true)"
if [[ -z "$W2_EXPORT_PYTHON" ]]; then
  echo 'Brak Python 3.9 lub nowszego na Macu.' >&2
  exit 1
fi
"$W2_EXPORT_PYTHON" - "$W2_EXPORT_DIR" <<'PY'
import hashlib, json, pathlib, sys
if sys.version_info < (3, 9):
    raise SystemExit('Potrzebny Python 3.9 lub nowszy.')
root = pathlib.Path(sys.argv[1])
manifest = json.loads((root / 'PACKAGE_SHA256.json').read_text())
for name, expected in manifest.items():
    path = root / name
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit('Niepelna lub zmieniona paczka: ' + name)
print('Odczyt karty W2. Zapis tylko do nowego ZIP-a w Pobranych.', flush=True)
PY
exec /usr/bin/sudo /usr/bin/env PYTHONDONTWRITEBYTECODE=1 \
  "$W2_EXPORT_PYTHON" "$W2_EXPORT_DIR/read_w2.py" --out "$HOME/Downloads"
