#!/usr/bin/env bash
# Family Ultra Tracker one-line installer for macOS / Linux, served by the family sheet (?a=sh).
# Usage: curl -fsSL '<web app url>?a=sh' | FUT_INVITE='FUT1....' bash
# Everything runs from main() at the very end, so a truncated download does nothing.
set -euo pipefail

main() {
  echo "Family Ultra Tracker __FUT_VERSION__ - preparing installer..."
  FUT_TMP="$(mktemp -d "${TMPDIR:-/tmp}/fut-install.XXXXXX")"
  trap 'rm -rf "$FUT_TMP"' EXIT
  local dir="$FUT_TMP"
  bundle >"$dir/bundle.b64"
  if ! base64 -d <"$dir/bundle.b64" >"$dir/bundle.zip" 2>/dev/null; then
    base64 -D -i "$dir/bundle.b64" -o "$dir/bundle.zip"   # older macOS
  fi
  mkdir "$dir/src"
  if command -v unzip >/dev/null 2>&1; then
    unzip -q "$dir/bundle.zip" -d "$dir/src"
  else
    python3 -m zipfile -e "$dir/bundle.zip" "$dir/src"
  fi
  # stdin is this script's pipe; the installer asks questions through /dev/tty instead
  bash "$dir/src/install.sh" </dev/null
}

bundle() {
  cat <<'FUT_B64_END'
__FUT_BUNDLE_B64__
FUT_B64_END
}

main "$@"
