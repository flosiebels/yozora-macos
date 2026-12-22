#!/usr/bin/env bash
#
# Makes a draft release on GitHub from what scripts/package.sh made.
#
#   scripts/release.sh
#
# With no argument, sign the update with the configured Sparkle key and
# include its verified feed in the draft. The feed address uses GitHub's
# latest release. Publish only after verifying the draft and assets.
#
#   scripts/release.sh --direct
#
# This explicit mode prepares a standalone, Apple-notarized ZIP download.
# It never generates a feed, signs an update or marks a release as latest.
# Keep --latest=false when publishing a direct download to preserve the
# existing update feed. Use the signed feed mode for automatic updates.
#
#   YOZORA_ASSET_FORMAT   dmg (default) or zip
#   YOZORA_RELEASE_NOTES  a file to use instead of generated notes
#   YOZORA_SPARKLE_ACCOUNT  named Sparkle account (default ed25519)
#   YOZORA_UPDATE_SIGNATURE  file containing a detached base64 Ed25519
#                            signature for a single notarized arm64 ZIP
#   YOZORA_REPO           the repository to release in. Without it,
#                         flosiebels/yozora.
#   YOZORA_DOWNLOAD_FROM  where the feed says the disk image is. Without it,
#                         the release's own address. For trying an update
#                         from a folder served on this Mac.
#   YOZORA_UPLOAD=0       stage local files only.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
core="${YOZORA_CORE:-$root/yozora}"
export PATH="$root/build/venv/bin:$PATH"
repo="${YOZORA_REPO:-flosiebels/yozora}"
version="$(tr -d '[:space:]' < "$core/yozora/version.txt")"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
  { echo 'Expected a three-part Yozora version.' >&2; exit 1; }
tag="v$version"
chromium="$(tr -d '[:space:]' < "$core/ungoogled-chromium/chromium_version.txt")"

direct=0
if [[ "${1:-}" == --direct ]]; then
  direct=1
  shift
fi
(( $# == 0 )) || { echo "Usage: scripts/release.sh [--direct]" >&2; exit 2; }
format="${YOZORA_ASSET_FORMAT:-dmg}"
(( direct )) && format=zip
[[ "$format" == dmg || "$format" == zip ]] ||
  { echo "Unsupported release format" >&2; exit 2; }
signature="${YOZORA_UPDATE_SIGNATURE:-}"
if [[ -n "$signature" ]]; then
  [[ "$format" == zip && "$direct" == 0 && -z "${YOZORA_SPARKLE_ACCOUNT:-}" && -f "$signature" ]] ||
    { echo "Use a detached signature only for a ZIP update without a Keychain account." >&2; exit 2; }
fi

images=("$root/build/Yozora-$version-"*."$format")
[[ -f "${images[0]}" ]] ||
  { echo "No $format for $version. Run the release package stage." >&2; exit 1; }
revision="$(git -C "$core" rev-parse --verify HEAD)"
if [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
  [[ -z "$(git -C "$core" status --porcelain --untracked-files=normal)" ]] ||
    { echo "Commit the browser source before uploading a release." >&2; exit 1; }
  [[ -z "${YOZORA_DOWNLOAD_FROM:-}" ]] ||
    { echo "Test URLs are only valid with YOZORA_UPLOAD=0." >&2; exit 1; }
fi

folder="$root/build/release/$version"
if (( direct )); then folder="$folder-direct"; fi
mkdir -p "$folder"
assets=()
for image in "${images[@]}"; do
  copy="$folder/$(basename "$image")"
  cp "$image" "$copy"
  if [[ "$format" == zip ]]; then
    python3 "$root/devutils/xcode_notary.py" "$copy" --verify
    if [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
      expected="$revision $(shasum -a 256 "$copy" | cut -d' ' -f1)"
      [[ -f "$image.receipt" && "$(cat "$image.receipt")" == "$expected" ]] ||
        { echo "ZIP receipt does not match the archive or browser commit." >&2; exit 1; }
    fi
  elif [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
    codesign --verify --strict "$copy"
    xcrun stapler validate "$copy"
    hdiutil verify -quiet "$copy"
  fi
  assets+=("$copy")
done

if (( ! direct )); then
  prefix="${YOZORA_DOWNLOAD_FROM:-https://github.com/$repo/releases/download/$tag/}"
  # Always generate the feed from just the validated assets for this run.
  staging="$(mktemp -d "$folder/.feed.XXXXXXXX")"
  trap 'rm -rf "$staging"' EXIT
  if [[ -n "$signature" ]]; then
    (( ${#assets[@]} == 1 )) || { echo "Expected one signed ZIP." >&2; exit 1; }
    python3 "$root/devutils/appcast.py" "${assets[0]}" "$signature" "$version" "$prefix" "$staging/appcast.xml"
  else
    sparkle="$("$root/scripts/sparkle.sh")"
    account="${YOZORA_SPARKLE_ACCOUNT:-ed25519}"
    cp "${assets[@]}" "$staging/"
    "$sparkle/bin/generate_appcast" --account "$account" --download-url-prefix "$prefix" "$staging"
  fi
  # In both modes verify the actual download against the app's public key.
  xcrun swift "$root/scripts/verify-feed.swift" "$root/scripts/update-key.pub" \
    "$staging/appcast.xml" "$version" "$prefix" "${assets[@]}"
  mv "$staging/appcast.xml" "$folder/appcast.xml"
  assets+=("$folder/appcast.xml")
fi

echo "Verified release files in $folder"
if [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
  extra=(--generate-notes)
  if [[ -n "${YOZORA_RELEASE_NOTES:-}" ]]; then
    extra=(--notes-file "$YOZORA_RELEASE_NOTES")
  elif (( direct )); then
    extra=(--notes "Apple-notarized manual download for macOS. This build is not on the automatic update feed.")
  fi
  gh release create "$tag" --repo "$repo" --target "$revision" --draft --latest=false \
    --title "Yozora $version (Chromium $chromium)" "${extra[@]}" "${assets[@]}"
fi
