#!/usr/bin/env bash
set -euo pipefail

# Generates a static, ad-free GitHub QR code (PNG + vector SVG) using qrencode.
# Usage: ./tools/generate_qr.sh <your-github-username> [repo-name]

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <your-github-username> [repo-name]" >&2
  exit 1
fi

GH_USER="$1"
REPO_NAME="${2:-Omni-Guardian-Industrial-SCADA}"
URL="https://github.com/${GH_USER}/${REPO_NAME}"

if ! command -v qrencode >/dev/null 2>&1; then
  echo "qrencode not found. Install via apt (Linux) or brew (macOS), or use your browser's built-in QR generator." >&2
  exit 1
fi

qrencode -s 12 -m 4 -l M -o omni_guardian_qr.png "${URL}"
qrencode -t SVG -m 4 -l M -o omni_guardian_qr.svg "${URL}"
echo "Generated omni_guardian_qr.png and omni_guardian_qr.svg for: ${URL}"
