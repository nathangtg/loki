#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:?Usage: build-homebrew-wheels.sh NEW_OUTPUT_DIRECTORY}"
PYTHON="${RELEASE_PYTHON:-/opt/homebrew/opt/python@3.12/bin/python3.12}"
[[ "$(uname -m)" == arm64 && "$OUT" == /* && ! -e "$OUT" ]] || exit 1
"$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3, 12)'

scratch="$(mktemp -d)"
trap 'rm -rf "${scratch:?}"' EXIT
mkdir -p "$OUT/wheels"

uv export --no-config --project "$ROOT/orchestration" --locked --no-dev --no-emit-project \
    --quiet --output-file "$scratch/locked.txt"
uv venv --no-project --no-config --no-python-downloads --python "$PYTHON" "$scratch/build"
uv pip sync --no-config --only-binary :all: --require-hashes --strict \
    --python "$scratch/build/bin/python" "$ROOT/scripts/release-build-requirements.txt"

# Select wheels for the minimum OS even when building on a newer Mac.
export PATH="$scratch/build/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=15.0
export CMAKE_ARGS="-DGGML_METAL=ON -DGGML_NATIVE=OFF -DCMAKE_OSX_ARCHITECTURES=arm64"
pip=("$scratch/build/bin/python" -m pip --isolated --disable-pip-version-check)
"${pip[@]}" download --platform macosx_15_0_arm64 --abi cp312 --python-version 3.12 \
    --implementation cp --no-build-isolation --require-hashes --no-deps \
    --dest "$scratch/downloads" --requirement "$scratch/locked.txt"
# Sources were hash-verified above; build without fetching any extra build dependencies.
for distribution in "$scratch/downloads/"*; do
    if [[ "$distribution" == *.whl ]]; then
        cp "$distribution" "$OUT/wheels/"
    else
        "${pip[@]}" wheel --no-cache-dir --no-index --no-build-isolation --no-deps \
            --wheel-dir "$OUT/wheels" "$distribution"
    fi
done
"$scratch/build/bin/python" - "$OUT" <<'PY'
import hashlib
import sys
from pathlib import Path

from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import parse_wheel_filename

root = Path(sys.argv[1])
platforms = list(mac_platforms((15, 0), "arm64"))
supported = set(cpython_tags((3, 12), ["cp312"], platforms)) | set(
    compatible_tags((3, 12), "cp312", platforms)
)
requirements = {}
for wheel in sorted((root / "wheels").glob("*.whl")):
    name, version, _, tags = parse_wheel_filename(wheel.name)
    if not tags & supported:
        raise SystemExit(f"Not compatible with CPython 3.12 on macOS 15 arm64: {wheel.name}")
    if name in requirements:
        raise SystemExit(f"More than one wheel for {name}")
    with wheel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    requirements[name] = f"{name}=={version} --hash=sha256:{digest}\n"
if not {"en-core-web-sm", "llama-cpp-python", "moonshine-voice"} <= requirements.keys():
    raise SystemExit("The wheelhouse is missing required packages.")
(root / "requirements.txt").write_text("".join(requirements.values()), encoding="ascii")
PY
