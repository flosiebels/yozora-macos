#!/usr/bin/env bash
#
# Builds Yozora's engine, one stage at a time.
#
#   ./build.sh [-m dev|release] [-a arm64|x86_64] [-s SDK_PATH] STAGE...
#
# Stages, in the order a first build needs them:
#
#   setup      a Python environment for the build tools (they need 3.13 or older)
#   fetch      the Chromium source at the version ungoogled-chromium is on
#   remote-check   prepare and verify source on a trusted Linux SSH host
#   remote-source  import that source instead of fetch deps patch
#   remote-clang   prepare a development code generation worker (arm64 only)
#   deps       what Yozora adds to that source from elsewhere (uBlock Origin)
#   patch      prune binaries, apply the patches, substitute domains
#   mount      sync Yozora source files after editing the core checkout
#   upstream   stop before the Yozora patches for quilt development
#   quilt      pass remaining arguments to quilt in that checkout
#   finish     brand a tree after applying its patch series with quilt
#   icon       put Yozora's icon into the source
#   ui         alias for mount, the pages now build with Chromium
#   toolchain  the compiler, Rust and Node the build uses
#   configure  write the build flags and generate the build files
#   check      compile the native UI objects and run workspace tests
#   compare    compare the checked window and pages with the archived UI
#   compile    build the browser and resume any previous work
#   all        setup fetch deps patch icon toolchain configure compile
#
# After compiling
#
#   run        start what was built, on a profile of its own
#   package    sign what was built, have it notarized, make a disk image
#              (scripts/package.sh says how, and with whose certificate)
#
# This is upstream's build.sh taken apart, so that a build which fails or is
# interrupted two hours in can be picked up where it stopped, and with a second
# configuration for working on the code:
#
#   release  upstream's flags: an official build, optimised across the whole
#            program. Slow to build; this is what gets shipped.
#   dev      a component build without that optimisation. Far quicker to build
#            and to rebuild after a change; not for shipping.
#
# Each configuration has its own output directory (out/Release, out/Dev), so
# both can exist side by side.
#
# The compile stage runs one Ninja job per 8 GiB of memory, at least one.
# To resume with a single job, run YOZORA_BUILD_JOBS=1 ./build.sh -m release compile
#
# Upstream builds with the macOS SDK of the Xcode its CI uses. With a newer
# Xcode installed, pass that older SDK with -s.
# A configuration remembers the SDK it was given: -s is needed once for each.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
src="$root/build/src"
export YOZORA_CORE="${YOZORA_CORE:-$root/yozora}"
[[ -f "$YOZORA_CORE/ungoogled-chromium/chromium_version.txt" ]] || {
  echo "Initialize Yozora with git submodule update --init --recursive." >&2
  exit 1
}
source_repo="$(cd "$YOZORA_CORE" && pwd -P)"
export YOZORA_CORE="$source_repo"
core="$source_repo/ungoogled-chromium"
logs="$root/build/logs"

mode=dev
arch=arm64
sdk=""

usage() {
  sed -n '3,33p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while getopts 'm:a:s:h' option; do
  case "$option" in
    m) mode="$OPTARG" ;;
    a) arch="$OPTARG" ;;
    s) sdk="$OPTARG" ;;
    h) usage ;;
    *) usage 2 >&2 ;;
  esac
done
shift $((OPTIND - 1))

[[ "$mode" == dev || "$mode" == release ]] || { echo "Unknown mode: $mode" >&2; exit 2; }
[[ "$arch" == arm64 || "$arch" == x86_64 ]] || { echo "Unknown architecture: $arch" >&2; exit 2; }
(( $# > 0 )) || usage 2 >&2

if [[ "$mode" == dev ]]; then out=out/Dev; else out=out/Release; fi

# A configuration keeps the SDK it was given with -s. Without this, the
# configure stage run again without the option wrote the flags anew without
# the SDK, and the build went back to Xcode's own, which is the one that
# does not work.
if [[ -z "$sdk" && -L "$src/$out/sdk/selected_macos_sdk" ]]; then
  kept="$(cd "$src/$out/sdk/selected_macos_sdk" 2> /dev/null && pwd -P || true)"
  if [[ -n "$kept" && -f "$kept/SDKSettings.json" ]]; then
    sdk="$kept"
    echo "Using the macOS SDK this configuration was given before: $sdk" >&2
  fi
fi

if [[ -n "$sdk" ]]; then
  [[ -f "$sdk/SDKSettings.json" ]] || { echo "Not a macOS SDK: $sdk" >&2; exit 2; }
  sdk="$(cd "$sdk" && pwd -P)"
fi

# The build tools are run as `python3`, and need 3.13 or older.
export PATH="$root/build/venv/bin:$PATH"

mkdir -p "$logs"

stage_setup() {
  if [[ -x "$root/build/venv/bin/python3" ]]; then return; fi
  local python=""
  for candidate in python3.13 python3.12 python3.11; do
    if command -v "$candidate" > /dev/null; then python="$candidate"; break; fi
  done
  [[ -n "$python" ]] || { echo "Python 3.11 to 3.13 is needed (brew install python@3.13)." >&2; exit 1; }
  "$python" -m venv "$root/build/venv"
  "$root/build/venv/bin/pip" install --quiet PySocks httplib2
}

stage_remote_check() {
  python3 "$root/devutils/remote_prepare.py" --arch "$arch"
}

stage_remote_source() {
  python3 "$root/devutils/remote_prepare.py" --arch "$arch" --output "$src"
}

stage_remote_clang() {
  [[ "$mode" == dev && "$arch" == arm64 && -n "${YOZORA_CODEGEN:-}" ]] || {
    echo 'Set YOZORA_CODEGEN to a trusted SSH host for an arm64 dev build.' >&2
    exit 2
  }
  python3 "$root/devutils/remote_codegen.py" --prepare
}

stage_fetch() {
  # Fetching puts the source back to how Chromium published it: everything
  # in the tree that is not that, a build included, is deleted.
  if [[ -d "$src/out" && "${YOZORA_REFETCH:-0}" != 1 ]]; then
    echo "build/src has been built in. Fetching again would delete that work;" >&2
    echo "set YOZORA_REFETCH=1 if that is what you want." >&2
    exit 1
  fi
  "$root/retrieve_and_unpack_resource.py" -g "$arch"
}

# uBlock Origin, as its author publishes it for Chromium. The browser loads it
# as a built-in extension from a folder in the app (see ublock.patch), so its
# files go into the source as they are, with a build file that lists every
# one of them: the build takes no folder without a list. A new version needs
# its number and the hash of its archive here, and a look at the two places
# where the browser goes by how uBlock Origin is written inside (see
# yozora_blocker.h in the core repository): yozora/check.mjs tries both.
ublock_version=1.76.4
ublock_sha256=4b1b27ed82e734d508ae6d255933c334f62f256e8a8aece92724b826828e3d5f

stage_deps() {
  local cache="$root/build/download_cache"
  local archive="$cache/ublock-origin-$ublock_version.zip"
  mkdir -p "$cache"
  if [[ ! -f "$archive" ]]; then
    curl --fail --location --silent --show-error --output "$archive.partial" \
      "https://github.com/gorhill/uBlock/releases/download/$ublock_version/uBlock0_$ublock_version.chromium.zip"
    mv "$archive.partial" "$archive"
  fi
  if [[ "$(shasum -a 256 "$archive" | cut -d' ' -f1)" != "$ublock_sha256" ]]; then
    echo "uBlock Origin $ublock_version is not the file that was expected: $archive" >&2
    exit 1
  fi
  local unpacked target="$src/third_party/ublock_origin"
  unpacked="$(mktemp -d)"
  unzip -q "$archive" -d "$unpacked"
  rm -rf "$target"
  mkdir -p "$target"
  mv "$unpacked/uBlock0.chromium" "$target/ublock_origin"
  rm -rf "$unpacked"
  {
    echo "# Written by ./build.sh (the deps stage). Not edited by hand."
    echo "#"
    echo "# uBlock Origin $ublock_version, copied file for file into the app's resources,"
    echo "# from where the browser loads it as a built-in extension."
    echo
    echo 'bundle_data("ublock_origin") {'
    echo '  sources = ['
    (cd "$target" && find ublock_origin -type f | LC_ALL=C sort | sed 's/.*/    "&",/')
    echo '  ]'
    echo '  outputs = [ "{{bundle_resources_dir}}/{{source_target_relative}}" ]'
    echo '}'
  } > "$target/BUILD.gn"
}

stage_mount() {
  python3 "$source_repo/devutils/sources.py" mount "$src"
}

stage_upstream() {
  if [[ -e "$src/.yozora-upstream" || -d "$src/out" ]]; then
    echo "Use a fresh source tree to apply the upstream patches." >&2
    exit 1
  fi
  python3 "$core/utils/prune_binaries.py" "$src" "$core/pruning.list"
  python3 "$core/utils/patches.py" apply "$src" "$core/patches" "$root/patches"
  touch "$src/.yozora-upstream"
}

stage_patch() {
  stage_upstream
  python3 "$source_repo/devutils/sources.py" validate
  python3 "$core/utils/patches.py" apply "$src" "$source_repo/patches"
  finalize_sources
}

stage_finish() {
  "$root/devutils/quilt.sh" push -a || {
    # Quilt returns 2 if the whole stack has already been applied.
    [[ "$?" == 2 ]] || exit 1
  }
  [[ "$("$root/devutils/quilt.sh" top)" == "$(awk '/^[^#].*\.patch$/ {p=$0} END {print p}' "$source_repo/patches/series")" ]] || {
    echo 'Apply and refresh the full patch series first.' >&2
    exit 1
  }
  finalize_sources
}

finalize_sources() {
  stage_mount
  touch "$src/.yozora-finalized"
  python3 "$core/utils/domain_substitution.py" apply \
    -r "$core/domain_regex.list" -f "$core/domain_substitution.list" "$src"
  # The substitution rewrites every Google address in the source. The few
  # Yozora needs as they are (the Chrome Web Store's, see patches/domains)
  # are put back.
  python3 "$source_repo/yozora/restore-domains.py" "$src"
  # The browser's own texts say "Chromium" where they name the browser, in
  # every language. They are made to say "Yozora", with the translations
  # carried over.
  python3 -I "$source_repo/yozora/rename-strings.py" "$src"
}

# Pages are regular GN resources. Keep the old stage name for existing commands.
stage_ui() {
  stage_mount
}

# The app's icon, and the logo on the browser's own pages. Chromium's build
# takes the icon as two files it does not make itself: app.icns, and
# Assets.car, the compiled catalog a newer macOS reads the icon from.
# Yozora's are in yozora/icon, made from the drawings there by
# yozora/icon/make.sh; the catalog is compiled here, by Xcode's actool.
stage_icon() {
  local icon="$source_repo/yozora/icon"
  local target="$src/chrome/app/theme/chromium/mac"
  [[ -d "$target" ]] || { echo "Fetch the source first: $target is not there." >&2; exit 1; }
  local made
  made="$(mktemp -d)"
  xcrun actool --compile "$made" --platform macosx --minimum-deployment-target 12.0 \
    --app-icon AppIcon --output-partial-info-plist "$made/partial.plist" \
    "$icon/Assets.xcassets" > /dev/null
  [[ -f "$made/Assets.car" ]] || { echo "actool made no Assets.car" >&2; exit 1; }
  cmp -s "$made/Assets.car" "$target/Assets.car" || cp "$made/Assets.car" "$target/Assets.car"
  cmp -s "$icon/app.icns" "$target/app.icns" || cp "$icon/app.icns" "$target/app.icns"
  # The icons to choose from in Yozora's settings: one picture of them all,
  # side by side, goes among the files of its pages.
  local pages="$src/chrome/browser/resources/yozora_shell"
  [[ -d "$pages" ]] || { echo "Run the patch stage first: $pages is not there." >&2; exit 1; }
  cmp -s "$icon/choices.png" "$pages/icons.png" || cp "$icon/choices.png" "$pages/icons.png"
  # Yozora's logo in place of Chromium's, in the pictures the browser's own
  # pages show a logo from (the settings, the page about the browser). Each
  # file of yozora/icon/logos goes where its path says; yozora/icon/logos.sh
  # makes them.
  local logo
  while IFS= read -r logo; do
    [[ -f "$src/$logo" ]] || { echo "Chromium has no $logo any more: see yozora/icon/logos.sh." >&2; exit 1; }
    cmp -s "$icon/logos/$logo" "$src/$logo" || cp "$icon/logos/$logo" "$src/$logo"
  done < <(git -C "$icon/logos" ls-files | LC_ALL=C sort)
  rm -rf "$made"
}

stage_toolchain() {
  "$root/retrieve_and_unpack_resource.py" -p "$arch"
}

write_flags() {
  local flags="$src/$out/args.gn"
  mkdir -p "$src/$out"
  cat "$core/flags.gn" "$root/flags.macos.gn" > "$flags"
  if [[ "$mode" == dev ]]; then
    # Whole-program optimisation and its profile are what make a release
    # build slow; a component build links in seconds after a change.
    # Precompiled headers, which only a build like this uses, do not compile
    # with the clang upstream pins.
    sed -i '' \
      -e 's/^is_official_build=true$/is_component_build=true/' \
      -e 's/^symbol_level=1$/symbol_level=0/' \
      -e '/^chrome_pgo_phase=2$/d' \
      -e '/^use_thin_lto=true$/d' \
      "$flags"
    echo 'enable_precompiled_headers=false' >> "$flags"
    if [[ "$arch" == arm64 && -n "${YOZORA_CODEGEN:-}" ]]; then
      echo 'cc_wrapper = "python3 ../../../../devutils/remote_codegen.py"' >> "$flags"
    fi
  fi
  if [[ -n "$sdk" ]]; then
    # The SDK has to be reached from inside the build directory.
    mkdir -p "$src/$out/sdk"
    ln -sfn "$sdk" "$src/$out/sdk/selected_macos_sdk"
    echo "mac_sdk_path = \"//$out/sdk/selected_macos_sdk\"" >> "$flags"
  fi
  if [[ "$arch" == arm64 ]]; then
    echo 'target_cpu = "arm64"' >> "$flags"
  else
    echo 'target_cpu = "x64"' >> "$flags"
  fi
}

stage_configure() {
  stage_mount
  write_flags
  cd "$src"

  # Bindgen asks xcrun for the SDK. Keep this override local to configuration.
  # GN records mac_sdk_path for Clang, while ANGLE needs xcrun to discover
  # Xcode's separate Metal toolchain when Ninja runs.
  if [[ -n "$sdk" ]]; then
    local -x SDKROOT="$sdk"
  fi

  "$root/devutils/prepare_devtools.sh"

  # Without CXX the bootstrap downloads another copy of clang from CIPD.
  [[ -x "$out/gn" ]] || CXX=clang++ ./tools/gn/bootstrap/bootstrap.py -o "$out/gn" --skip-generate-buildfiles
  [[ -x third_party/rust-toolchain/bin/bindgen ]] || ./tools/rust/build_bindgen.py --skip-test
  # Since Chromium 157: the tool that lets C++ call Rust, which the flags
  # name (rust_crubit_root). Upstream's build_crubit.sh builds it.
  [[ -x third_party/rust-toolchain/crubit/bin/cc_bindings_from_rs ]] || "$root/build_crubit.sh"
  "./$out/gn" gen "$out" --fail-on-unused-args --threads=3
}

stage_check() {
  stage_mount
  cd "$src"
  "./$out/gn" check "$out" '//chrome/browser/ui/yozora:*' --threads=3
  "./$out/gn" check "$out" '//chrome/browser/ui/webui/yozora:*' --threads=3
  python3 "$root/devutils/run_ninja.py" -C "$out" \
    yozora_state_tests yozora_frame_preview chrome/browser/resources/yozora_shell:resources \
    obj/chrome/browser/ui/yozora/impl/{workspace,workspace_profile}.o \
    obj/chrome/browser/ui/webui/yozora/impl/{yozora_ui,yozora_page_handler,yozora_profiles,yozora_shell_host,yozora_updater_mac}.o \
    obj/chrome/browser/ui/webui/yozora/impl/window_{controller,commands,search,services,board,menus,spaces}.o \
    obj/chrome/browser/ui/views/frame/yozora/yozora_{overlay_view,page_view,peek_view,scrim_view,shell_view,window_controls_mac}.o \
    obj/chrome/browser/ui/views/frame/browser_view/browser_view.o \
    obj/chrome/browser/ui/views/frame/browser_frame_view_mac/browser_frame_view_mac.o \
    obj/chrome/browser/ui/webui/configs/chrome_web_ui_configs.o \
    obj/chrome/browser/chrome_browser_interface_binders_webui_parts_desktop/chrome_browser_interface_binders_webui_parts_desktop.o \
    obj/chrome/browser/ui/browser_command_controller_impl/browser_command_controller.o \
    obj/chrome/browser/core/app_controller_mac.o
  "./$out/yozora_state_tests"
}

stage_compare() {
  local preview="$src/$out/yozora_frame_preview"
  [[ -x "$preview" ]] || {
    echo 'Build the UI preview with the check stage before comparing the interface.' >&2
    exit 1
  }
  YOZORA_SRC="$src" YOZORA_OUT="$src/$out" \
    YOZORA_PREVIEW="${YOZORA_PREVIEW:-$root/build/visual-diffs}" \
    node "$source_repo/devutils/tests/visual/compare.mjs"
}

stage_compile() {
  stage_mount
  cd "$src"
  # One file of Yozora's pages no patch can carry, because it is a picture:
  # the icon stage puts it there.
  [[ -f chrome/browser/resources/yozora_shell/icons.png ]] ||
    { echo "Run the icon stage first: the picture of Yozora's icons is not in the source." >&2; exit 1; }
  # Only the browser. Upstream also builds chromedriver, which it ships and
  # Yozora does not.
  local -a compile=(python3 "$root/devutils/run_ninja.py" -C "$out" chrome)
  if [[ "$mode" == dev && "$arch" == arm64 && -n "${YOZORA_CODEGEN:-}" ]]; then
    grep -Fqx 'cc_wrapper = "python3 ../../../../devutils/remote_codegen.py"' "$out/args.gn" || {
      echo 'Run configure with YOZORA_CODEGEN set to enable development offloading.' >&2
      exit 2
    }
    python3 "$root/devutils/remote_codegen.py" --build "${compile[@]}"
  else
    "${compile[@]}"
  fi
}

stage_run() {
  local binary="$src/$out/Yozora.app/Contents/MacOS/Yozora"
  [[ -x "$binary" ]] || { echo "Nothing is built in $src/$out yet: run the compile stage." >&2; exit 1; }
  # A profile of its own, next to the build: not an installed browser's, and
  # gone with the build directory. YOZORA_PROFILE names another place.
  local profile="${YOZORA_PROFILE:-$root/build/profiles/$mode}"
  mkdir -p "$profile"
  local flags=("--user-data-dir=$profile")
  if [[ "$mode" == dev && "${YOZORA_KEYCHAIN:-0}" != 1 ]]; then
    # A development build is a different program to macOS after every
    # rebuild, and the keychain would ask about it each time. So, as
    # Chromium's own developers run theirs, it does without the keychain.
    # Nor does it ask to be the default browser.
    flags+=(--use-mock-keychain --no-default-browser-check)
    echo "Development build: what this profile saves (passwords, cookies) is not"
    echo "protected by the keychain. It is for trying things, not for real logins."
    echo "YOZORA_KEYCHAIN=1 uses the keychain all the same."
  fi
  echo "Profile: $profile"
  exec "$binary" "${flags[@]}"
}

stage_package() {
  "$root/scripts/package.sh" "$src/$out/Yozora.app"
}

run_stage() {
  local name="$1"
  echo "==> $name ($mode, $arch)"
  case "$name" in
    remote-check) stage_remote_check ;;
    remote-source) stage_remote_source ;;
    remote-clang) stage_remote_clang ;;
    setup | fetch | deps | upstream | patch | mount | finish | icon | ui | toolchain | configure | check | compare | compile | run | package) "stage_$name" ;;
    *) echo "Unknown stage: $name" >&2; exit 2 ;;
  esac
}

if [[ "$1" == quilt ]]; then
  shift
  exec "$root/devutils/quilt.sh" "$@"
fi
for stage in "$@"; do
  if [[ "$stage" == all ]]; then
    for each in setup fetch deps patch icon toolchain configure compile; do run_stage "$each"; done
  else
    run_stage "$stage"
  fi
done
