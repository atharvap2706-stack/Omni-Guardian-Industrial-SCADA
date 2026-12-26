# Changelog

All notable changes to **Omni-Guardian** by **Team Mach-360** are documented here.

## \[v1.1.0\] — 2026

### Added

* **Dual-Mode Manager & Team Fault Notifications:** Added `MACHINE_ID`, `MACHINE_NAME`, and `MACHINE_ZONE` tagging plus instant local AP phone alerts (popup banner, optional audio/vibration, browser notification, and 12-event `/api/alerts` log) and optional internet push alerts via `ntfy.sh` or Discord/Slack webhooks (AP + STA dual mode).
* **New Commands:** Added `TEST_ALERT` (for live booth/manager alert demos) and `ID:id=...,name=...,zone=...` (for runtime machine tagging).
* **Real-Life Industrial Use Cases Panel:** Embedded directly on the `192.168.4.1` Web SCADA dashboard and documented in `README.md` and the Complete Guide PDF.
* **Complete Setup & Operations Guide PDF:** Added a printable multi-page guide for `pdfs/` covering wiring, 3-strike protection, manager alerts, and cross-platform setup.

### Fixed

* **Missing Graphs on Mobile Web SCADA:** Replaced single-shot `cl.send()` with `POLLOUT`-aware `512 B` chunked streaming (`_send_all`), split the UI into four low-RAM pure-ASCII byte chunks (`HTML_PARTS`), switched mobile polling to `XMLHttpRequest`, and isolated all 4 `<canvas>` charts (`All 4 | RPM | Temp | Vib | Power`) with independent error guards.

## \[v1.0.0\] — 2026

### Added

* Initial public release of **Omni-Guardian** (ESP32 MicroPython edge firmware, 3-strike fault cutoff, MPU6050 `±8g` + die temp, INA219, IR optical tach, SSD1306 OLED, 180 s MicroSD black-box CSV dump, offline Wi-Fi AP HMI, and cross-platform `scada_v3.py` desktop console).
* Complete beginner-friendly documentation, SVG wiring/fault diagrams, exhibition posters, and GitHub Actions syntax CI.