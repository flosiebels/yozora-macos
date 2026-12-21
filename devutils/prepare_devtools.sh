#!/usr/bin/env bash
# Replace the bundled tools after pruning the Chromium source tree.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root/build/src"
devtools=third_party/devtools-frontend/src

# DevTools runs these binaries on the build host, even for a cross-build.
# Use the paths its GN rules, JavaScript and Python already agree on.
case "$(uname -m)" in
  arm64) host=mac-arm64 ;;
  x86_64) host=mac-amd64 ;;
  *) echo "Unsupported build host: $(uname -m)" >&2; exit 1 ;;
esac
for tool in esbuild tsc; do
  command -v "$tool" >/dev/null || { echo "Missing $tool in PATH" >&2; exit 1; }
done
mkdir -p "$devtools/third_party/esbuild" "third_party/typescript/$host/src/lib"
ln -sfn "$(readlink -f "$(command -v esbuild)")" "$devtools/third_party/esbuild/esbuild"
ln -sfn "$(readlink -f "$(command -v tsc)")" "third_party/typescript/$host/src/lib/tsc"

# The esbuild module and its executable must have the same version.
version="$(esbuild --version)"
module="$root/build/esbuild-node/node_modules/esbuild"
if [[ ! -f "$module/package.json" ]] ||
  [[ "$(node -p 'require(process.argv[1]).version' "$module/package.json")" != "$version" ]]; then
  npm install --prefix "$root/build/esbuild-node" --no-save --package-lock=false \
    --no-bin-links --ignore-scripts --omit=optional --no-audit --no-fund "esbuild@$version"
fi
rm -rf "$devtools/node_modules/esbuild"
ln -s "$module" "$devtools/node_modules/esbuild"
