#!/usr/bin/env bash
#
# Fetches Sparkle, the framework Yozora updates itself with, and says where
# it is.
#
#   scripts/sparkle.sh
#
# Prints the folder Sparkle is unpacked in: Sparkle.framework, which
# scripts/package.sh puts into the app, and bin, the tools scripts/release.sh
# signs a release with. It is fetched once, as its authors publish it, and
# checked against the hash below. A new version needs its number and the
# hash of its archive here.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
version=2.10.1
sha256=1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27

cache="$root/build/download_cache"
archive="$cache/Sparkle-$version.tar.xz"
unpacked="$root/build/sparkle/$version"

if [[ ! -d "$unpacked/Sparkle.framework" ]]; then
  mkdir -p "$cache"
  if [[ ! -f "$archive" ]]; then
    curl --fail --location --silent --show-error --output "$archive.partial" \
      "https://github.com/sparkle-project/Sparkle/releases/download/$version/Sparkle-$version.tar.xz"
    mv "$archive.partial" "$archive"
  fi
  if [[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" != "$sha256" ]]; then
    echo "Sparkle $version is not the file that was expected: $archive" >&2
    exit 1
  fi
  rm -rf "$unpacked.partial" "$unpacked"
  mkdir -p "$unpacked.partial"
  tar -xJf "$archive" -C "$unpacked.partial"
  mv "$unpacked.partial" "$unpacked"
fi

echo "$unpacked"
