#!/bin/bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || { echo 'Potrzebny Python 3.9 lub nowszy.' >&2; exit 1; }
"$PYTHON" - "$ROOT" <<'PY'
import hashlib,json,pathlib,sys
if sys.version_info < (3,9):raise SystemExit('Potrzebny Python 3.9 lub nowszy.')
p=pathlib.Path(sys.argv[1])
for name,digest in json.loads((p/'PACKAGE_SHA256.json').read_text()).items():
    f=p/name
    if not f.is_file() or f.is_symlink() or hashlib.sha256(f.read_bytes()).hexdigest()!=digest:
        raise SystemExit('Uszkodzony pakiet: '+name)
print('PASS: integralność narzędzia. Pełny obraz karty zapiszę w Pobranych.',flush=True)
PY
RECEIPT="$ROOT/LAST_EXPORT_VERIFIED.json"
/usr/bin/sudo /usr/bin/env PYTHONDONTWRITEBYTECODE=1 "$PYTHON" "$ROOT/full_w2.py" --out "$HOME/Downloads" --receipt "$RECEIPT" "$@"
ARCHIVE="$("$PYTHON" -c 'import json,sys; print(json.load(open(sys.argv[1]))["archive"])' "$RECEIPT")"
/usr/bin/open -R "$ARCHIVE"
