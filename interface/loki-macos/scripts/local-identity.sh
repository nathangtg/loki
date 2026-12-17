#!/usr/bin/env bash
# Creates (once) and prints a local self-signed code-signing identity in its own
# keychain so rebuilding Loki.app preserves macOS TCC permissions (Accessibility,
# Screen Recording, Microphone, Input Monitoring) across rebuilds.
#
# Not an Apple Developer ID — strictly for local development on this Mac.
set -euo pipefail

KEYCHAIN="${LOKI_DEV_KEYCHAIN:-$HOME/Library/Keychains/loki-dev.keychain-db}"
IDENTITY="${LOKI_DEV_IDENTITY:-Loki Local Dev}"
KEYCHAIN_PASS="loki-local-dev"

if security find-identity -v -p codesigning "$KEYCHAIN" 2>/dev/null | grep -Fq "$IDENTITY"; then
    echo "$IDENTITY"
    exit 0
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

cat > "$TMP_DIR/cert.cfg" <<EOF
[ req ]
distinguished_name = dn
x509_extensions = v3_req
prompt = no

[ dn ]
CN = $IDENTITY

[ v3_req ]
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
basicConstraints = critical, CA:false
EOF

openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$TMP_DIR/key.pem" \
    -out "$TMP_DIR/cert.pem" \
    -days 3650 \
    -config "$TMP_DIR/cert.cfg" >/dev/null 2>&1

openssl pkcs12 -export \
    -inkey "$TMP_DIR/key.pem" \
    -in "$TMP_DIR/cert.pem" \
    -out "$TMP_DIR/id.p12" \
    -passout "pass:$KEYCHAIN_PASS" >/dev/null 2>&1

if [ ! -f "$KEYCHAIN" ]; then
    security create-keychain -p "$KEYCHAIN_PASS" "$KEYCHAIN"
fi
security set-keychain-settings "$KEYCHAIN"
security unlock-keychain -p "$KEYCHAIN_PASS" "$KEYCHAIN"
security import "$TMP_DIR/id.p12" -k "$KEYCHAIN" -P "$KEYCHAIN_PASS" -T /usr/bin/codesign >/dev/null
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$KEYCHAIN_PASS" "$KEYCHAIN" >/dev/null

# Ensure the custom keychain is in the user search list without dropping existing keychains.
EXISTING="$(security list-keychains -d user | tr -d '"' | awk '{$1=$1};1')"
if ! printf '%s\n' "$EXISTING" | grep -Fxq "$KEYCHAIN"; then
    # shellcheck disable=SC2086
    security list-keychains -d user -s $EXISTING "$KEYCHAIN"
fi

echo "$IDENTITY"
