#!/usr/bin/env bash
# Builds Loki.app (release) into interface/loki-macos/.build/Loki.app.
#
# Usage (from anywhere): interface/loki-macos/scripts/bundle.sh
# Environment:
#   SWIFT_BUILD_FLAGS  extra flags for `swift build` (for example --disable-sandbox in a
#                      restricted environment). Empty by default.
#   CODESIGN_IDENTITY  signing identity; "-" (ad hoc) by default. No Developer ID is needed.
#   LOKI_BUNDLE_RUNTIME  set to 1 to build runtime/ (needs Rust) and ship loki-runtime in
#                      Contents/Helpers. It is not started by the app yet. Off by default.
#   LOKI_RELEASE_VERSION  stable version (X.Y.Z) for the managed Homebrew bundle.
#   LOKI_RELEASE_WHEELS   absolute path to build-homebrew-wheels.sh output.
#   LOKI_RELEASE_OUTPUT   new absolute output directory for the release build.
set -euo pipefail
IFS=$'\n\t'

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="$(cd "$PKG_DIR/../.." && pwd)"
cd "$PKG_DIR"

APP="$PKG_DIR/.build/Loki.app"
ICONSET="$PKG_DIR/.build/AppIcon.iconset"
IDENTITY="${CODESIGN_IDENTITY:--}"
RELEASE_VERSION="${LOKI_RELEASE_VERSION:-}"
if [[ -n "$RELEASE_VERSION" ]]; then
    [[ "$RELEASE_VERSION" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 1
    [[ "$(uname -m)" == arm64 && "${LOKI_RELEASE_WHEELS:?}" == /* && "${LOKI_BUNDLE_RUNTIME:-0}" == 0 ]] || exit 1
    [[ "${LOKI_RELEASE_OUTPUT:?}" == /* && ! -e "$LOKI_RELEASE_OUTPUT" ]] || exit 1
    mkdir "$LOKI_RELEASE_OUTPUT"
    APP="$LOKI_RELEASE_OUTPUT/Loki.app"
    ICONSET="$LOKI_RELEASE_OUTPUT/AppIcon.iconset"
fi

# Preserve the existing space-separated developer build flags.
IFS=$' \t\n'
# shellcheck disable=SC2086
swift build -c release ${SWIFT_BUILD_FLAGS:-}
# shellcheck disable=SC2086
BIN_DIR="$(swift build -c release ${SWIFT_BUILD_FLAGS:-} --show-bin-path)"
IFS=$'\n\t'

if [[ -z "$RELEASE_VERSION" ]]; then
    rm -rf "${APP:?}" "${ICONSET:?}"
fi
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cp "$BIN_DIR/LokiOrb" "$APP/Contents/MacOS/LokiOrb"
cp Resources/Info.plist "$APP/Contents/Info.plist"

FM_HELPER="$APP/Contents/Helpers/LokiAppleFM"
if [ -f "$BIN_DIR/LokiAppleFM" ]; then
    mkdir -p "$APP/Contents/Helpers"
    cp "$BIN_DIR/LokiAppleFM" "$FM_HELPER"
fi

MAC_BRIDGE_HELPER="$APP/Contents/Helpers/LokiMacBridge"
if [ -f "$BIN_DIR/LokiMacBridge" ]; then
    mkdir -p "$APP/Contents/Helpers"
    cp "$BIN_DIR/LokiMacBridge" "$MAC_BRIDGE_HELPER"
fi

HELPER="$APP/Contents/Helpers/loki-runtime"
if [ "${LOKI_BUNDLE_RUNTIME:-0}" = "1" ]; then
    RUNTIME_MANIFEST="$PKG_DIR/../../runtime/Cargo.toml"
    cargo build --release --manifest-path "$RUNTIME_MANIFEST"
    mkdir -p "$APP/Contents/Helpers"
    cp "$(dirname "$RUNTIME_MANIFEST")/target/release/loki-runtime" "$HELPER"
fi

# The icon is drawn by the app itself (the same renderer as the live bubble), then packed.
"$APP/Contents/MacOS/LokiOrb" --export-icon "$ICONSET"
iconutil --convert icns "$ICONSET" --output "$APP/Contents/Resources/AppIcon.icns"

# Build number: commit count when available, otherwise the value in Info.plist.
if BUILD_NUMBER="$(git -C "$PKG_DIR" rev-list --count HEAD 2>/dev/null)" && [ -n "$BUILD_NUMBER" ]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $BUILD_NUMBER" "$APP/Contents/Info.plist"
fi

if [[ -n "$RELEASE_VERSION" ]]; then
    [[ -x "$FM_HELPER" ]] || exit 1
    plist="$APP/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $RELEASE_VERSION" "$plist"
    /usr/libexec/PlistBuddy -c "Set :LSMinimumSystemVersion 15.0" "$plist"
    /usr/libexec/PlistBuddy -c "Add :LokiManagedBackend bool true" "$plist"
    backend="$APP/Contents/Resources/Backend"
    mkdir -p "$backend/wheels"
    git -C "$ROOT" archive HEAD orchestration/server.py orchestration/src \
        orchestration/model-manifests orchestration/pyproject.toml orchestration/uv.lock \
        orchestration/.python-version orchestration/README.md |
        tar -xf - -C "$backend" --strip-components 1
    cp "$ROOT/LICENSE" "$ROOT/NOTICE" "$APP/Contents/Resources/"
    cp "$LOKI_RELEASE_WHEELS/requirements.txt" "$backend/"
    cp "$LOKI_RELEASE_WHEELS"/wheels/*.whl "$backend/wheels/"
fi

plutil -lint "$APP/Contents/Info.plist" >/dev/null
sign() {
    if [ -n "${CODESIGN_KEYCHAIN:-}" ]; then
        codesign --force --keychain "$CODESIGN_KEYCHAIN" --sign "$IDENTITY" "$@"
    else
        codesign --force --sign "$IDENTITY" "$@"
    fi
}
# Helpers are signed first so the bundle seal covers already-signed executables.
if [ -f "$FM_HELPER" ]; then
    sign "$FM_HELPER"
fi
if [ -f "$MAC_BRIDGE_HELPER" ]; then
    sign "$MAC_BRIDGE_HELPER"
fi
if [ -f "$HELPER" ]; then
    sign "$HELPER"
fi
sign "$APP"

echo "$APP"
