#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

version="${1:?Usage: render-homebrew-cask.sh X.Y.Z SHA256}"
sha="${2:?Expected SHA-256}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 1
[[ "$sha" =~ ^[a-f0-9]{64}$ ]] || exit 1
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
sed -e "s/@VERSION@/$version/g" -e "s/@SHA256@/$sha/g" "$dir/loki.cask.rb.in"
