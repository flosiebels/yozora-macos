#!/usr/bin/env bash
#
# Makes a build into something to install: signs the app, has Apple notarize
# it, and puts it in a disk image.
#
#   scripts/package.sh [path/to/Yozora.app]
#
# Without a path it takes the release build (build/src/out/Release). The app
# is copied before anything is done to it, so the build stays as it was. What
# comes out is build/package/Yozora.app and build/Yozora-<version>-<arch>.dmg.
#
# The app is given Yozora's own version, the one in yozora/yozora/version.txt: the
# build gives it Chromium's, and two releases made on one Chromium would
# carry the same number. Chromium's version is not lost by that. It is
# compiled into the browser, which shows both wherever it says its version,
# and it is kept in the app's Info.plist as ChromiumVersion.
#
# It is also made to keep itself up to date: Sparkle is put into it
# (scripts/sparkle.sh fetches it), with the address of the feed it asks for
# newer versions and the public half of the key a release is signed with,
# scripts/update-key.pub (scripts/release.sh says how a release is made). An
# app signed ad hoc is for one Mac and is left without all that, and so is
# any app when there is no key or with YOZORA_UPDATES=0.
#
# Who signs it:
#
#   YOZORA_SIGN_IDENTITY   the certificate to sign with, by name or hash.
#                          Without it, the one "Developer ID Application"
#                          certificate in the keychain; "-" signs ad hoc, for
#                          this Mac only, and nothing is sent to Apple.
#   YOZORA_NOTARY_PROFILE  the keychain profile notarytool signs in with
#                          (`xcrun notarytool store-credentials`). Without it,
#                          "yozora-notary". No credentials are kept here.
#   YOZORA_NOTARIZE=0      sign, but skip notarization for a local test.
#   YOZORA_NOTARIZER=xcode use the signed-in Xcode team for notarization.
#                          Return a ZIP with a stapled app in place of a DMG.
#
# Passkeys kept on this Mac and used with Touch ID need one more thing: a
# provisioning profile, scripts/Yozora.provisionprofile. The browser keeps
# those passkeys in a keychain group of its own, and offers them only when
# its signature claims that group. macOS lets an app claim a keychain group
# only when a profile from the developer's account says it may; an app that
# claims one without a profile is ended as it starts. The profile is made
# once at developer.apple.com: an App ID with the app's bundle identifier,
# then a profile of the kind "Developer ID" for that App ID and the
# certificate the app is signed with. The file is not kept in the repository;
# it can be downloaded there again at any time. Its team must be the one the browser
# was built with (MAC_TEAM_ID in chrome/app/theme/chromium/BRANDING). Without
# the file the script checks Xcode's installed profiles. Only local test
# packages may omit the passkey entitlement.
#
#   YOZORA_PROVISIONING_PROFILE  another place for that file.
#
# The signing itself follows upstream's sign_and_package_app.sh: every bundle
# under its own identifier, with upstream's entitlements.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
core="${YOZORA_CORE:-$root/yozora}"
export PATH="$root/build/venv/bin:$PATH"
built="${1:-$root/build/src/out/Release/Yozora.app}"
[[ -d "$built" ]] || { echo "No app at $built: build the release configuration first." >&2; exit 1; }

name="$(basename "$built" .app)"
stage="$root/build/package"
app="$stage/$name.app"
entitlements="$root/entitlements"

identity="${YOZORA_SIGN_IDENTITY:-}"
ad_hoc=0
[[ "$identity" == "-" ]] && ad_hoc=1
notarize="${YOZORA_NOTARIZE:-1}"
(( ad_hoc )) && notarize=0
notarizer="${YOZORA_NOTARIZER:-notarytool}"
[[ "$notarizer" == notarytool || "$notarizer" == xcode ]] ||
  { echo "YOZORA_NOTARIZER must be notarytool or xcode" >&2; exit 1; }
profile="${YOZORA_NOTARY_PROFILE:-yozora-notary}"
updates="${YOZORA_UPDATES:-1}"
(( ad_hoc )) && updates=0
[[ -f "$root/scripts/update-key.pub" ]] || updates=0
provisioning=""
passkeys=0
if (( ! ad_hoc )); then
  # A renewed Developer ID has the same name as its predecessor. Match the
  # certificate in the signed profile before copying or signing the bundle.
  if (( notarize )); then
    signing="$(python3 "$root/devutils/signing.py")"
  else
    signing="$(python3 "$root/devutils/signing.py" --optional)"
  fi
  identity="$(printf '%s\n' "$signing" | sed -n '1p')"
  provisioning="$(printf '%s\n' "$signing" | sed -n '2p')"
  [[ -f "$provisioning" ]] && passkeys=1
  if (( notarize && (! updates || ! passkeys) )); then
    echo 'Distribution requires passkeys and the existing update feed.' >&2
    exit 1
  fi
fi
# Where an installed browser asks for newer versions: a file of the newest
# release, which scripts/release.sh uploads with it.
feed="https://github.com/${YOZORA_REPO:-flosiebels/yozora}/releases/latest/download/appcast.xml"

echo "==> copy"
rm -rf "$stage"
mkdir -p "$stage"
ditto "$built" "$app"

echo "==> version"
yozora_version="$(tr -d '[:space:]' < "$core/yozora/version.txt")"
[[ "$yozora_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
  { echo "yozora/yozora/version.txt must hold three numbers, like 0.1.0" >&2; exit 1; }
chromium_version="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist")"
expected="$(tr -d '[:space:]' < "$core/ungoogled-chromium/chromium_version.txt")"
[[ "$chromium_version" == "$expected" ]] ||
  { echo "The built Chromium version $chromium_version differs from $expected." >&2; exit 1; }
/usr/libexec/PlistBuddy \
  -c "Add :ChromiumVersion string $chromium_version" \
  -c "Set :CFBundleShortVersionString $yozora_version" \
  -c "Set :CFBundleVersion $yozora_version" \
  "$app/Contents/Info.plist"

sparkle="$app/Contents/Frameworks/Sparkle.framework"
if (( updates )); then
  echo "==> updater"
  update_key="$(tr -d '[:space:]' < "$root/scripts/update-key.pub")"
  ditto "$("$root/scripts/sparkle.sh")/Sparkle.framework" "$sparkle"
  # Sparkle's two services are for apps in Apple's sandbox, which a browser
  # is not.
  rm -rf "$sparkle/Versions/B/XPCServices" "$sparkle/XPCServices"
  # The browser starts the updater when its app names a feed
  # (yozora_updater_mac.mm). Looked for when the browser starts and every
  # hour; what is found is fetched and put in place when the browser quits.
  /usr/libexec/PlistBuddy \
    -c "Add :SUFeedURL string $feed" \
    -c "Add :SUPublicEDKey string $update_key" \
    -c "Add :SUEnableAutomaticChecks bool true" \
    -c "Add :SUScheduledCheckInterval integer 3600" \
    -c "Add :SUAutomaticallyUpdate bool true" \
    "$app/Contents/Info.plist"
else
  echo "==> no updater: this app will not update itself"
fi
# Extended attributes left on the files make macOS ask about incoming
# connections (ungoogled-chromium-macos issue 17).
xattr -cr "$app"

framework="$app/Contents/Frameworks/$name Framework.framework"
helpers="$framework/Helpers"
libraries="$framework/Libraries"

sign() {
  if (( ad_hoc )); then
    codesign --sign - --force "$@"
  else
    codesign --sign "$identity" --force --timestamp "$@"
  fi
}

identifier_of() {
  /usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$1"
}

echo "==> sign"
bundle_id="$(identifier_of "$app/Contents/Info.plist")"

# From the inside out: a bundle's signature covers what is inside it.
for tool in chrome_crashpad_handler app_mode_loader web_app_shortcut_copier; do
  [[ -e "$helpers/$tool" ]] || continue
  sign --identifier "$tool" --options restrict,library,runtime,kill "$helpers/$tool"
done

# Each helper under the identifier its own Info.plist gives it: signed as
# anything else, the permissions macOS grants do not reach it
# (ungoogled-chromium-macos issue 361).
for helper in "$helpers"/*.app; do
  id="$(identifier_of "$helper/Contents/Info.plist")"
  case "$helper" in
    *"Renderer).app")
      sign --identifier "$id" --options restrict,kill,runtime \
        --entitlements "$entitlements/helper-renderer-entitlements.plist" "$helper" ;;
    *"GPU).app")
      sign --identifier "$id" --options restrict,kill,runtime \
        --entitlements "$entitlements/helper-gpu-entitlements.plist" "$helper" ;;
    *)
      sign --identifier "$id" --options restrict,library,runtime,kill "$helper" ;;
  esac
done

# Which libraries there are changes with Chromium's releases: all that are.
for library in "$libraries"/*.dylib; do
  [[ -e "$library" ]] || continue
  sign --identifier "$(basename "$library" .dylib)" "$library"
done

sign --identifier "$(identifier_of "$framework/Resources/Info.plist")" "$framework"

if (( updates )); then
  # Sparkle, from the inside out: its two programs, then the framework.
  sign --options runtime "$sparkle/Versions/B/Autoupdate"
  sign --options runtime "$sparkle/Versions/B/Updater.app"
  sign "$sparkle"
fi

app_entitlements="$entitlements/app-entitlements.plist"
if (( passkeys )); then
  echo "==> passkeys"
  allowed="$stage/profile.plist"
  security cms -D -i "$provisioning" > "$allowed"
  team="$(/usr/libexec/PlistBuddy -c 'Print :TeamIdentifier:0' "$allowed")"
  app_id="$(/usr/libexec/PlistBuddy -c 'Print :Entitlements:com.apple.application-identifier' "$allowed")"
  every_mac="$(/usr/libexec/PlistBuddy -c 'Print :ProvisionsAllDevices' "$allowed" 2> /dev/null || true)"
  rm -f "$allowed"
  [[ "$app_id" == "$team.$bundle_id" || "$app_id" == "$team.*" ]] || {
    echo "$provisioning is for $app_id, but this app is $team.$bundle_id" >&2
    exit 1
  }
  [[ "$every_mac" == true ]] || {
    echo "$provisioning is not of the kind \"Developer ID\": it would only work on the Macs it lists" >&2
    exit 1
  }
  # The group's name is compiled into the browser, with the team in it.
  group="$team.$bundle_id.webauthn"
  grep -a -q -F "$group" "$framework/$name Framework" || {
    echo "This build does not look for its passkeys in $group:" >&2
    echo "it was built with another MAC_TEAM_ID in chrome/app/theme/chromium/BRANDING than $team." >&2
    exit 1
  }
  ditto --noextattr "$provisioning" "$app/Contents/embedded.provisionprofile"
  app_entitlements="$stage/app-entitlements.plist"
  cp "$entitlements/app-entitlements.plist" "$app_entitlements"
  /usr/libexec/PlistBuddy \
    -c "Add :com.apple.application-identifier string $team.$bundle_id" \
    -c "Add :keychain-access-groups array" \
    -c "Add :keychain-access-groups:0 string $group" \
    "$app_entitlements"
else
  echo "==> no passkeys on this Mac: no provisioning profile, or signed ad hoc"
fi

if (( ad_hoc )); then
  sign --identifier "$bundle_id" --options restrict,library,runtime,kill \
    --entitlements "$app_entitlements" "$app"
else
  sign --identifier "$bundle_id" --options restrict,library,runtime,kill \
    --entitlements "$app_entitlements" \
    --requirements "=designated => identifier \"$bundle_id\" and anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] /* exists */ and certificate leaf[field.1.2.840.113635.100.6.1.13] /* exists */" \
    "$app"
fi

echo "==> verify"
codesign --verify --deep --strict "$app"
for bundle in "$app" "$helpers"/*.app; do
  signed_as="$(codesign -dv "$bundle" 2>&1 | sed -n 's/^Identifier=//p')"
  wanted="$(identifier_of "$bundle/Contents/Info.plist")"
  [[ "$signed_as" == "$wanted" ]] || {
    echo "$bundle is signed as $signed_as, but its bundle identifier is $wanted" >&2
    exit 1
  }
done
if (( passkeys )); then
  rm -f "$app_entitlements"
  # macOS ends an app whose signature claims what its profile does not
  # allow. Asking the app its version starts it far enough to find out.
  "$app/Contents/MacOS/$name" --version > /dev/null || {
    echo "macOS does not start the app as signed: $provisioning does not allow" >&2
    echo "what the signature claims, or is not for the certificate it was signed with." >&2
    exit 1
  }
fi
if (( ! ad_hoc )); then
  for signed in "$app" "$libraries"/*.dylib; do
    [[ -e "$signed" ]] || continue
    details="$(codesign -dvvv "$signed" 2>&1)"
    grep -q '^Authority=Developer ID Application:' <<< "$details" ||
      { echo "$signed is not signed with a Developer ID Application certificate" >&2; exit 1; }
    grep -q '^Timestamp=' <<< "$details" ||
      { echo "$signed has no signing timestamp" >&2; exit 1; }
  done
fi

if (( notarize )) && [[ "$notarizer" == xcode ]]; then
  echo "==> notarize via the Xcode developer team"
  exec python3 "$root/devutils/xcode_notary.py" "$app" --submit
fi

if (( notarize )); then
  echo "==> notarize (this waits for Apple, usually a few minutes)"
  archive="$stage/notarize.zip"
  result="$stage/notary-result.json"
  ditto -c -k --keepParent "$app" "$archive"
  xcrun notarytool submit --wait --output-format json --keychain-profile "$profile" "$archive" \
    > "$result" || true
  status="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("status", ""))' "$result" 2> /dev/null || true)"
  submission="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("id", ""))' "$result" 2> /dev/null || true)"
  if [[ "$status" != "Accepted" ]]; then
    echo "Apple did not accept the app (status: ${status:-none})." >&2
    [[ -z "$submission" ]] ||
      xcrun notarytool log --keychain-profile "$profile" "$submission" >&2 || true
    exit 1
  fi
  rm -f "$archive" "$result"
  xcrun stapler staple "$app"
  xcrun stapler validate "$app"
  spctl --assess --type execute --verbose=2 "$app"
else
  echo "==> not notarized"
fi

echo "==> disk image"
version="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist")"
arch="$(lipo -archs "$app/Contents/MacOS/$name" | tr ' ' '-')"
image="$root/build/$name-$version-$arch.dmg"
folder="$stage/image"
mkdir -p "$folder"
ditto "$app" "$folder/$name.app"
ln -s /Applications "$folder/Applications"
rm -f "$image"
hdiutil create -quiet -volname "$name" -srcfolder "$folder" -format UDZO -ov "$image"
rm -rf "$folder"
if (( ! ad_hoc )); then
  codesign --sign "$identity" --timestamp "$image"
fi
if (( notarize )); then
  xcrun notarytool submit --wait --keychain-profile "$profile" "$image" > /dev/null
  xcrun stapler staple "$image"
  xcrun stapler validate "$image"
  codesign --verify --strict "$image"
  hdiutil verify -quiet "$image"
fi

echo "Version:    $yozora_version (Chromium $chromium_version)"
echo "App:        $app"
echo "Disk image: $image"
