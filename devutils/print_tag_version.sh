#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
upstream="${YOZORA_CORE:-$root/yozora}/ungoogled-chromium"
printf '%s-%s.%s\n' "$(cat "$upstream/chromium_version.txt")" "$(cat "$upstream/revision.txt")" "$(cat "$root/revision.txt")"
