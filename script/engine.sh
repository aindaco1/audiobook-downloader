#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
out="${BUILD_DIR:-$PWD/dist}"
python="${PYTHON:-$out/env/bin/python}"
if [[ ! -x "$python" ]]; then
  python3.11 -m venv "$out/env"
  "$python" -m pip install -r requirements.txt pyinstaller
fi
"$python" -m PyInstaller --noconfirm --name BookEngine --onedir --console \
  --distpath "$out" --workpath "$out/py" --specpath "$out" --paths "$PWD" \
  --hidden-import keyring.backends.macOS --collect-all aioslsk --exclude-module torch \
  --exclude-module whisper --exclude-module numpy --exclude-module tkinter \
  --add-data "$PWD/speech_check.py:." \
  --add-data "$PWD/catalog.json:." --add-data "$PWD/joins.json:." \
  --add-data "$PWD/covers.json:." --add-data "$PWD/repairs.json:." engine.py
