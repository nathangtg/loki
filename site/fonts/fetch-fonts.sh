#!/usr/bin/env bash
# Downloads the self-hosted Source Serif 4 files (SIL Open Font License 1.1) used by site/css/site.css.
# Files come from the fontsource build pinned to version 5.3.2 on jsDelivr. Commit the results.
set -euo pipefail
IFS=$'\n\t'

cd "$(dirname "${BASH_SOURCE[0]}")"

BASE="https://cdn.jsdelivr.net/fontsource/fonts/source-serif-4@5.3.2"
for variant in latin-400-normal latin-400-italic latin-600-normal latin-700-normal; do
    curl --fail --silent --show-error --location \
        "$BASE/$variant.woff2" --output "source-serif-4-$variant.woff2"
done

curl --fail --silent --show-error --location \
    "https://raw.githubusercontent.com/adobe-fonts/source-serif/release/LICENSE.md" --output "LICENSE.md"

shasum -a 256 ./*.woff2 LICENSE.md
