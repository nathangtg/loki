#!/usr/bin/env bash
# Converts a macOS screen recording (.mov / .mp4) into a crisp, GitHub-friendly
# hero GIF at assets/demo-offline.gif using ffmpeg palettegen/paletteuse.
#
# Usage:
#   ./scripts/make_demo_gif.sh ~/Desktop/loki-demo.mov
set -euo pipefail

if [ $# -lt 1 ]; then
    echo "Usage: $0 <input.mov|mp4> [output.gif]" >&2
    exit 2
fi

INPUT="$1"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT="${2:-$ROOT_DIR/assets/demo-offline.gif}"

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "Error: ffmpeg is required (install with: brew install ffmpeg)" >&2
    exit 1
fi

PALETTE="$(mktemp /tmp/loki-palette-XXXXXX.png)"
trap 'rm -f "$PALETTE"' EXIT

FILTERS="fps=15,scale=960:-1:flags=lanczos"

ffmpeg -y -i "$INPUT" -vf "${FILTERS},palettegen=stats_mode=diff" "$PALETTE" >/dev/null 2>&1
ffmpeg -y -i "$INPUT" -i "$PALETTE" -lavfi "${FILTERS}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" "$OUTPUT" >/dev/null 2>&1

SIZE="$(du -h "$OUTPUT" | awk '{print $1}')"
echo "Wrote $OUTPUT ($SIZE)"
