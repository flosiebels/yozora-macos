#!/usr/bin/env bash
#
# Makes a draft release on GitHub from what scripts/package.sh made.
#
#   scripts/release.sh
#
# Takes the disk image of the version in yozora/yozora/version.txt, signs it with
# the update key in the login keychain, writes the feed that installed
# browsers read (appcast.xml), and uploads both as a draft release. Nothing
# reaches an installed browser until the draft is published on GitHub: the
# feed's address is the one of the newest published release.
#
#   YOZORA_REPO           the repository to release in. Without it,
#                         flosiebels/yozora.
#   YOZORA_DOWNLOAD_FROM  where the feed says the disk image is. Without it,
#                         the release's own address. For trying an update
#                         from a folder served on this Mac.
#   YOZORA_UPLOAD=0       write the feed, upload nothing.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
core="${YOZORA_CORE:-$root/yozora}"
repo="${YOZORA_REPO:-flosiebels/yozora}"
version="$(tr -d '[:space:]' < "$core/yozora/version.txt")"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
  { echo 'Expected a three-part Yozora version.' >&2; exit 1; }
tag="v$version"
chromium="$(tr -d '[:space:]' < "$core/ungoogled-chromium/chromium_version.txt")"

images=("$root/build/Yozora-$version-"*.dmg)
[[ -f "${images[0]}" ]] ||
  { echo "No disk image of $version in build: run ./build.sh -m release package." >&2; exit 1; }

if [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
  # The release repo and its default branch can be different from the
  # platform checkout. Anchor the draft to the exact browser revision.
  revision="$(git -C "$core" rev-parse --verify HEAD)"
  git -C "$core" diff --quiet HEAD -- ||
    { echo "Commit the browser source before uploading a release." >&2; exit 1; }
  for image in "${images[@]}"; do
    codesign --verify --strict "$image"
    xcrun stapler validate "$image"
  done
fi
sparkle="$("$root/scripts/sparkle.sh")"
if [[ "$("$sparkle/bin/generate_keys" -p)" != "$(tr -d '[:space:]' < "$root/scripts/update-key.pub")" ]]; then
  echo 'The Sparkle signing key must match the installed update key.' >&2
  exit 1
fi
folder="$root/build/release/$version"
rm -rf "$folder"
mkdir -p "$folder"
cp "${images[@]}" "$folder/"

"$sparkle/bin/generate_appcast" \
  --download-url-prefix "${YOZORA_DOWNLOAD_FROM:-https://github.com/$repo/releases/download/$tag/}" \
  "$folder"
[[ -f "$folder/appcast.xml" ]] || { echo "No feed was written to $folder" >&2; exit 1; }

echo "Feed and disk image: $folder"
if [[ "${YOZORA_UPLOAD:-1}" == 1 ]]; then
  gh release create "$tag" --repo "$repo" --target "$revision" --draft --title "Yozora $version (Chromium $chromium)" \
    --generate-notes "$folder"/*.dmg "$folder/appcast.xml"
fi
