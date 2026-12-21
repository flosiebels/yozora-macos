#!/usr/bin/env bash
# Chromium's source distribution omits native build-host tools. Install a
# matched executable and module from the platform lockfile outside the source.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
src="$root/build/src"
devtools="$src/third_party/devtools-frontend/src"
tools="$root/build/web-tools"
lock="$root/devutils/web-tools"
case "$(uname -m)" in
  arm64) host=mac-arm64; cpu=arm64 ;;
  x86_64) host=mac-amd64; cpu=x64 ;;
  *) echo "Unsupported build host: $(uname -m)" >&2; exit 1 ;;
esac
tsc="$tools/node_modules/@typescript/typescript-darwin-$cpu/lib/tsc"
esbuild="$tools/node_modules/@esbuild/darwin-$cpu/bin/esbuild"
module="$tools/node_modules/esbuild"
mkdir -p "$tools"
if [[ ! -x "$tsc" || ! -x "$esbuild" || ! -f "$module/package.json" ]] ||
   ! cmp -s "$lock/package-lock.json" "$tools/installed.lock" ||
   ! cmp -s "$lock/package.json" "$tools/package.json"; then
  cp "$lock/package.json" "$lock/package-lock.json" "$tools/"
  npm ci --prefix "$tools" --include=optional --ignore-scripts --no-audit --no-fund
  [[ -x "$tsc" && -x "$esbuild" ]] || {
    echo 'npm did not install the macOS host binaries for this architecture.' >&2
    exit 1
  }
  cp "$lock/package-lock.json" "$tools/installed.lock"
fi

[[ "$("$esbuild" --version)" == "$(node -p 'require(process.argv[1]).version' "$module/package.json")" ]]
"$tsc" --version
mkdir -p "$devtools/third_party/esbuild" "$src/third_party/typescript/$host/src/lib"
link_tool() {
  local from="$1" to="$2"
  if [[ -L "$to" && "$(readlink "$to")" == "$from" ]]; then return; fi
  if [[ -e "$to" && ! -L "$to" ]]; then
    [[ ! -e "$to.yozora-original" ]] || {
      echo "Move your local tool aside first: $to" >&2
      exit 1
    }
    mv "$to" "$to.yozora-original"
  fi
  ln -sfn "$from" "$to"
}
link_tool "$esbuild" "$devtools/third_party/esbuild/esbuild"
link_tool "$tsc" "$src/third_party/typescript/$host/src/lib/tsc"
link_tool "$module" "$devtools/node_modules/esbuild"
