# Stall & Utility Tools

## Generating a Static GitHub QR Code (Any OS)
Avoid third-party "dynamic" QR websites that expire or add redirects. Use either free static method:

### Option 1 — Built-In Browser Tool (Windows, macOS, Linux)
1. Open your public GitHub repository in Chrome, Edge, or Brave.
2. Right-click anywhere on the page → **Create QR Code for this page** → **Download**.

### Option 2 — High-Res PNG & Vector SVG via CLI (Linux / macOS)
```bash
./tools/generate_qr.sh <your-github-username>
```
Requires `qrencode` (`sudo apt install qrencode` on Ubuntu/Debian/Mint, or `brew install qrencode` on macOS).
