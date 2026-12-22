#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

APP="${1:?Usage: sign-homebrew-app.sh LOKI_APP OUTPUT_ZIP}"
ZIP="${2:?Expected output ZIP}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$APP" == /*/Loki.app && "$ZIP" == /*.zip && ! -e "$ZIP" ]] || exit 1
: "${APPLE_CERTIFICATE_P12_B64:?}" "${APPLE_CERTIFICATE_PASSWORD:?}"
: "${APPLE_NOTARY_KEY_B64:?}" "${APPLE_NOTARY_KEY_ID:?}" "${APPLE_NOTARY_ISSUER:?}"
[[ "$APPLE_NOTARY_KEY_ID" =~ ^[A-Z0-9]{10}$ ]] || exit 1
[[ "$APPLE_NOTARY_ISSUER" =~ ^[A-Fa-f0-9-]{36}$ ]] || exit 1

set +x
umask 077
scratch="$(mktemp -d)"
keychain="$scratch/signing.keychain-db"
cleanup() {
    security delete-keychain "$keychain" 2>/dev/null || true
    rm -rf "${scratch:?}"
}
trap cleanup EXIT

printf '%s' "$APPLE_CERTIFICATE_P12_B64" | base64 -D > "$scratch/export.p12"
printf '%s' "$APPLE_NOTARY_KEY_B64" | base64 -D > "$scratch/AuthKey_${APPLE_NOTARY_KEY_ID}.p8"
# Rewrap the certificate inside the private scratch directory so the real passphrase never enters argv.
openssl pkcs12 -in "$scratch/export.p12" -passin env:APPLE_CERTIFICATE_PASSWORD -nodes |
    openssl pkcs12 -export -out "$scratch/import.p12" -passout pass:
unset APPLE_CERTIFICATE_PASSWORD APPLE_CERTIFICATE_P12_B64 APPLE_NOTARY_KEY_B64
security create-keychain -p '' "$keychain"
security unlock-keychain -p '' "$keychain"
security import "$scratch/import.p12" -k "$keychain" -P '' -T /usr/bin/codesign >/dev/null
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k '' "$keychain" >/dev/null
identity="$(security find-identity -v -p codesigning "$keychain" |
    awk '/"Developer ID Application: / { print $2 }')"
[[ "$identity" =~ ^[A-F0-9]{40}$ ]] || exit 1

codesign --force --keychain "$keychain" --sign "$identity" --timestamp --options runtime \
    "$APP/Contents/Helpers/LokiAppleFM"
codesign --force --keychain "$keychain" --sign "$identity" --timestamp --options runtime \
    --entitlements "$ROOT/interface/loki-macos/Resources/Release.entitlements" "$APP"
codesign --verify --deep --strict "$APP"

ditto -c -k --sequesterRsrc --keepParent "$APP" "$scratch/submit.zip"
xcrun notarytool submit "$scratch/submit.zip" \
    --key "$scratch/AuthKey_${APPLE_NOTARY_KEY_ID}.p8" \
    --key-id "$APPLE_NOTARY_KEY_ID" --issuer "$APPLE_NOTARY_ISSUER" \
    --wait --timeout 30m --output-format json > "$scratch/notary.json"
if ! jq -e '.status == "Accepted"' "$scratch/notary.json" >/dev/null; then
    jq -r '"Notarization " + .status + " (submission " + .id + ")"' "$scratch/notary.json" >&2
    exit 1
fi
xcrun stapler staple "$APP"
xcrun stapler validate "$APP"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"
