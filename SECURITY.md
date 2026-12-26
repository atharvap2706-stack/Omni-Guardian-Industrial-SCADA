# Security & Electrical Safety Notes

## Reporting Issues
If you discover a security concern, please report it privately via the repository's **Security** tab (GitHub Security Advisories) rather than posting sensitive details publicly.

## Credentials & Local Network
- `firmware/main.py` includes a **demo** offline Wi-Fi Access Point passphrase (`AP_PASS`) for bench exhibitions. Change `AP_SSID` and `AP_PASS` before deploying outside a controlled bench or demo table.
- The local web HMI (`http://192.168.4.1`) runs unauthenticated plain HTTP on an isolated offline AP; do not bridge or expose it to the public internet.

## Electrical Safety
- Omni-Guardian v1.0 is a **low-voltage DC educational testbed**.
- Never connect mains AC voltage directly to the ESP32, L298N, INA219, or jumper wires. Industrial AC retrofits require properly rated enclosures, non-invasive current transformers, external temperature probes, and opto-isolated relays/contactors.
