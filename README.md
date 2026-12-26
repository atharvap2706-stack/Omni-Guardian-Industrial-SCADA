# OMNI-GUARDIAN — Edge-Autonomous Motor Health & Safety System

![Omni-Guardian Banner](media/banner.svg)

**Built by Team Mach-360** | **Top-10 Finalist — 9th Place (out of 50+ Teams)** at the **Canada–India Future Skills Summit 2026**

> **Zero-cloud, edge-first predictive safety for rotating machinery.** Omni-Guardian fuses vibration, die temperature, voltage/current, and optical RPM locally on an **ESP32 DevKit V1 (MicroPython)**, filters false bumps with a **3-strike confirmation engine**, cuts motor power autonomously on sustained danger, saves a **180-second pre-failure MicroSD black-box CSV**, and sends **machine-specific fault alerts** to managers and operators.

---

## Why We Built Omni-Guardian

| Approach | Reaction Speed | Works Offline? | Forensics & Alerts |
| :--- | :--- | :--- | :--- |
| **Basic Fuse / Thermal Breaker** | Reactive (trips *after* overload) | Yes | None — no pre-failure data or manager alerts |
| **Cloud-Only IIoT Dashboard** | Slow (depends on Wi-Fi & server) | No | Fails when plant internet drops |
| **Omni-Guardian (Edge Node)** | **1 Hz local cutoff at the motor** | **Yes (100% offline)** | **180 s MicroSD CSV + Local & Remote Manager Alerts** |

---

## Real-Life Industrial Use Cases

* **Factory Conveyors & CNC Spindles:** Catches bearing wear (rising vibration) and jammed belts (current surge + RPM drop) before motors burn out or halt an assembly line.
* **Water & Coolant Pumps:** Detects dry-running, impeller blockage, and overheating early, cutting power automatically and alerting supervisors *which exact pump* tripped.
* **HVAC Blowers & Cold-Storage Compressors:** Protects 24/7 ventilation and refrigeration motors in hospitals, server rooms, and warehouses from silent failures.
* **Agricultural Irrigation & Borewell Pumps:** Guards rural motors offline against voltage brownouts and dry loads, with optional push notifications straight to the operator's phone.
* **Robotic Arms & Automated Packaging Lines:** Delivers edge-speed auto cutoff and 180-second black-box CSV logs so engineers can trace root causes without cloud dependency.

---

## Key Features (v1.1.0)

* **4-Parameter Edge Sensing:** MPU6050 (`0x68`, `±8g` 25 Hz burst vibration + internal die temp), INA219 (`0x40`, voltage/current/power), and IR optical tachometer (`D32`, 15 ms debounce + 5-sample median + EMA filter).
* **3-Strike Fault Engine:** `STOPPED → NORMAL → WARN 1/3 → WARN 2/3 → FAULT` across `OVER_TEMP`, `HIGH_VIB`, `OVER_CURR`, `BROWNOUT`, `UNDER_RPM`, and `OVER_RPM` (with a 3.5 s spin-up grace window).
* **Dual-Mode Manager & Team Fault Alerts:**
  * **Machine Identity Tagging:** Each unit reports `MACHINE_ID`, `MACHINE_NAME`, and `MACHINE_ZONE` (editable in `firmware/main.py` or live via `ID:`).
  * **Offline Local Broadcast (`192.168.4.1`):** Every connected manager/operator phone gets an instant fault banner, optional audio/vibration alarm, and a 12-event **Manager Alert Log** (`/api/alerts`).
  * **Optional Remote Push (`ntfy.sh` / Webhook):** Runs in AP + STA dual mode so faults can also push straight to phones anywhere once `STA_SSID` + `NTFY_TOPIC` (or `WEBHOOK_URL`) are configured.
* **Upgraded Mobile Web SCADA (`http://192.168.4.1`):** POLLOUT-safe chunked HTTP streaming ensures all **4 live HTML5 `<canvas>` graphs** (`All 4 | RPM | Temp | Vib | Power`) render reliably on phones without truncation.
* **Cross-Platform Desktop SCADA (`scada/scada_v3.py`):** Runs on **Windows, macOS, and Linux** over `115200 baud` UART JSON with live threshold tuning and continuous CSV logging (`omni_guardian_telemetry.csv`).
* **180-Second Black-Box Forensics:** Automatically flushes the last 3 minutes of rolling RAM telemetry to `/sd/failure_<uptime>.csv` on fault latch.

---

## System Diagrams

### Wiring & Hardware Pinout

![Omni-Guardian Wiring Diagram](media/diagrams/wiring_diagram.svg)

### 3-Strike Fault Confirmation Engine

![3-Strike Fault Engine](media/diagrams/fault_engine.svg)

---

## Hardware Pinout Summary (ESP32 DevKit V1)

| Component | Interface / Address | ESP32 Pins |
| :--- | :--- | :--- |
| **MPU6050** (Vib `±8g` + Die Temp) | I2C `0x68` | `SDA D21`, `SCL D22` |
| **INA219** (Voltage + Current) | I2C `0x40` | `SDA D21`, `SCL D22` |
| **SSD1306 OLED** (128×64) | I2C `0x3C` | `SDA D21`, `SCL D22` |
| **IR Optical Tachometer** | Digital IRQ (`PULL_UP`) | `D32` |
| **L298N Motor Driver (Ch. B)** | PWM + DIR (`ENB` jumper ON) | `D27` (`IN3`), `D14` (`IN4`) |
| **Piezo Buzzer (2000 Hz)** | PWM | `D25` |
| **RGB Status LED** | Digital Out | `D26` (R), `D33` (G), `D13` (B) |
| **MicroSD Card Module** | SPI2 | `SCK D18`, `MOSI D23`, `MISO D19`, `CS D5` |

---

## Quick Start (Windows, macOS, Linux)

1. **Read the Complete Guide:** Open **`pdfs/Omni-Guardian-Complete-Guide.pdf`** (or start with [`docs/BEGINNER_BUILD_GUIDE.md`](docs/BEGINNER_BUILD_GUIDE.md)).
2. **Flash the ESP32:** Open [`firmware/main.py`](firmware/main.py) in **Thonny**, set `MACHINE_ID` / `MACHINE_NAME` / `MACHINE_ZONE` if desired, save it to the ESP32 as `main.py`, and press **Reset**.
3. **Open Mobile Web SCADA (Offline):**
   * Connect your phone to Wi-Fi **`Omni-Guardian-AP`** (default demo password: `mach360og` — change outside bench demos).
   * Tap **Stay connected** if your phone warns about no internet, then open **`http://192.168.4.1`**.
   * Tap **Enable Phone Alerts** and **Test Manager Alert** to verify live machine notifications.
4. **Launch Desktop SCADA (Optional, Any OS):**

   ```bash
   pip install -r scada/requirements.txt
   python scada/scada_v3.py
   ```

   *(See [`docs/OS_SERIAL_SETUP.md`](docs/OS_SERIAL_SETUP.md) for Windows `COMx`, macOS `/dev/cu.*`, and Linux `/dev/ttyUSB*` setup.)*

---

## Repository Structure

```text
Omni-Guardian-Industrial-SCADA/
├── README.md                     # Project overview, use cases, pinout & quick start
├── CHANGELOG.md                  # Release history (v1.0.0 → v1.1.0)
├── firmware/                     # ESP32 MicroPython edge firmware (main.py, boot.py)
├── scada/                        # Cross-platform Python desktop SCADA (scada_v3.py)
├── docs/                         # Beginner guide, wiring, architecture, OS serial & roadmap
├── pdfs/                         # Printable Complete Setup & Operations Guide PDF
├── media/                        # Banner, wiring/fault SVG diagrams & exhibition posters
├── sample_data/                  # Example MicroSD & laptop CSV logs
└── tools/                        # Static GitHub QR code generator
```

---

## Prototype Limits & Industrial Roadmap

* **Current Prototype:** Low-voltage DC bench testbed reading the MPU6050's internal die temperature sensor.
* **Planned Industrial AC Retrofit:** Preserves the exact ESP32 firmware and 3-strike engine while swapping in an external stator contact temperature probe, split-core CT current clamp, and opto-isolated AC relay/contactor cutoff. See [`docs/ROADMAP.md`](docs/ROADMAP.md) for details.

---

## License

Released under the **MIT License** — see [`LICENSE`](LICENSE). Built by **Team Mach-360**.