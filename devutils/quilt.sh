#!/usr/bin/env bash
# Apply only Yozora's patches on top of the pruned, platform-patched baseline.
set -euo pipefail

platform="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
: "${YOZORA_CORE:=$platform/yozora}"
export QUILT_PATCHES="$(cd "$YOZORA_CORE/patches" && pwd -P)"
export QUILT_SERIES=series
export QUILT_DIFF_ARGS="-p ab --no-timestamps --no-index"
export QUILT_REFRESH_ARGS="-p ab --no-timestamps --no-index"
export QUILT_PUSH_ARGS="--fuzz=0"
cd "$platform/build/src"
if [[ ! -f .yozora-upstream || -e .yozora-finalized ]]; then
  echo 'Use a fresh development checkout after ./build.sh setup fetch deps upstream.' >&2
  echo 'Run quilt before domain substitution and branding.' >&2
  exit 1
fi
command -v quilt >/dev/null || { echo "Install quilt with brew install quilt." >&2; exit 1; }
exec quilt --quiltrc - "$@"
