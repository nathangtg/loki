#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

APP="${1:?Usage: smoke-homebrew-app.sh LOKI_APP X.Y.Z}"
VERSION="${2:?Expected version}"
PYTHON="${RELEASE_PYTHON:-/opt/homebrew/opt/python@3.12/bin/python3.12}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$APP/Contents/Resources/Backend"
plist="$APP/Contents/Info.plist"
plutil -lint "$plist"
[[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$plist")" == "$VERSION" ]] || exit 1
[[ "$(/usr/libexec/PlistBuddy -c 'Print :LokiManagedBackend' "$plist")" == true ]] || exit 1
[[ "$(/usr/libexec/PlistBuddy -c 'Print :LSMinimumSystemVersion' "$plist")" == "15.0" ]] || exit 1
for binary in "$APP/Contents/MacOS/LokiOrb" "$APP/Contents/Helpers/LokiAppleFM"; do
    [[ "$(lipo -archs "$binary")" == arm64 ]] || exit 1
done
codesign --verify --deep --strict "$APP"

scratch="$(mktemp -d)"
trap 'rm -rf "${scratch:?}"' EXIT
uv venv --no-config --no-project --offline --no-python-downloads --python "$PYTHON" "$scratch/venv"
python="$scratch/venv/bin/python"
uv pip sync --no-config --offline --no-index --only-binary :all: --require-hashes --link-mode copy \
    --python "$python" --find-links "$BACKEND/wheels" "$BACKEND/requirements.txt"
uv pip check --no-config --offline --python "$python"
"$python" -c 'import ApplicationServices, mlx.core, moonshine_voice, qdrant_client, llama_cpp, en_core_web_sm'
"$python" "$ROOT/scripts/smoke-homebrew-server.py" "$BACKEND/server.py" "$scratch"
codesign --verify --deep --strict "$APP"
