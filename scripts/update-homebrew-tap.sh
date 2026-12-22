#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

version="${1:?Usage: update-homebrew-tap.sh X.Y.Z EXPECTED_SHA256}"
expected="${2:?Expected SHA-256}"
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
scratch="$(mktemp -d)"
trap 'rm -rf "${scratch:?}"' EXIT
bash "$dir/render-homebrew-cask.sh" "$version" "$expected" > "$scratch/loki.rb"
ruby -c "$scratch/loki.rb"

url="https://github.com/nathangtg/loki/releases/download/v$version/Loki-$version-macos-arm64.zip"
curl --fail --silent --show-error --location --retry 3 --max-time 600 \
    --proto '=https' --proto-redir '=https' "$url" --output "$scratch/asset.zip"
actual="$(shasum -a 256 "$scratch/asset.zip" | cut -d ' ' -f 1)"
[[ "$actual" == "$expected" ]] || { printf '%s\n' "Release asset checksum mismatch." >&2; exit 1; }

: "${GH_TOKEN:?Supply a token scoped to nathangtg/homebrew-loki.}"
repo="repos/nathangtg/homebrew-loki"
branch="$(gh api "$repo" --jq '.default_branch')"
[[ -n "$branch" ]] || exit 1
commit="$(gh api "$repo/commits" --method GET -f "sha=$branch" -f per_page=1 --jq '.[0].sha')"
[[ "$commit" =~ ^[a-f0-9]{40}$ ]] || exit 1
gh api "$repo/git/trees/$commit?recursive=1" > "$scratch/tree.json"
sha="$(jq -er 'if .truncated then error("Incomplete tap tree") else
    ([.tree[] | select(.path == "Casks/loki.rb" and .type == "blob") | .sha][0] // "") end' "$scratch/tree.json")"

if [[ -n "$sha" ]]; then
    [[ "$sha" =~ ^[a-f0-9]{40}$ ]] || exit 1
    gh api "$repo/git/blobs/$sha" --jq '.content' | openssl base64 -d > "$scratch/current.rb"
    if cmp -s "$scratch/current.rb" "$scratch/loki.rb"; then
        printf '%s\n' "Tap already points to $version."
        exit 0
    fi
    ruby -rrubygems -e '
        current = File.read(ARGV[0]).scan(/^\s*version "([0-9]+\.[0-9]+\.[0-9]+)"\s*$/).flatten
        abort "Refusing to replace an unrecognized, newer, or conflicting cask." unless
          current.size == 1 && Gem::Version.new(ARGV[1]) > Gem::Version.new(current.first)
    ' "$scratch/current.rb" "$version"
fi

jq -n --rawfile file "$scratch/loki.rb" --arg version "$version" --arg branch "$branch" --arg sha "$sha" '
    {message: ("chore: update Loki cask to " + $version), content: ($file | @base64), branch: $branch}
    + if $sha == "" then {} else {sha: $sha} end
' | gh api "$repo/contents/Casks/loki.rb" --method PUT --input - --jq '.commit.html_url'
