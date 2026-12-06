# Omni-Guardian-Industrial-SCADA
Top-10 Finalist (9th/50+) @ Canada-India Future Skills Summit 2026 | Edge-Autonomous ESP32 Motor Protection, 3-Min RAM Black-Box &amp; Dual-Node SCADA System

# Omni-Guardian: Edge-Autonomous Industrial SCADA & Black-Box Telemetry Node

![Platform](https://img.shields.io/badge/Platform-ESP32%20MicroPython-blue)
![SCADA](https://img.shields.io/badge/Desktop%20SCADA-Python%20%7C%20Matplotlib-green)
![Interface](https://img.shields.io/badge/Wireless%20HMI-HTML5%20Canvas%20%7C%20Zero--Router%20AP-orange)
![Award](https://img.shields.io/badge/Award-Top--10%20Finalist%20(9th%2F50%2B)%20%40%20Canada--India%20Future%20Skills%20Summit%202026-brightgreen)

> **Top-10 Prize Winner (9th Place out of 50+ Hardware Entries)** at the **Canada–India Future Skills Summit 2026** (*Theme: Future of Manufacturing in India — Smart Factories & Industry 4.0 to 5.0*), jointly hosted by ITM Skills University, Humber Polytechnic (Canada), and the Canada Fund for Local Initiatives at the CIDCO Exhibition & Convention Centre, Navi Mumbai.

**Omni-Guardian** is a sub-₹1,800 edge-autonomous industrial motor protection and telemetry node built for small and medium manufacturing workshops (MSMEs). While commercial PLC-SCADA installations cost ₹2 Lakh–₹10+ Lakh per machine, Omni-Guardian delivers 4-domain real-time sensor fusion, a 3-spike noise-rejection safety state machine, an aircraft-style 3-minute circular RAM pre-failure black-box flight recorder, and simultaneous wired USB + router-free Wi-Fi SCADA dashboards.

---

## Core Engineering Architecture

1. **4-Domain Real-Time Sensor Fusion:**
   * **Thermal:** LM35 precision analog sensing on `ADC1 (D35)` with 20-sample microvolt oversampling.
   * **Mechanical Vibration:** MPU6050 3-axis MEMS accelerometer (`I2C 0x68`) sampling peak-to-peak g-force windows at 200 Hz.
   * **Rotational Kinematics:** Hardware falling-edge interrupt (`D32`) measuring microsecond blade-pass periods (`time.ticks_us()`) with exponential smoothing and `15,000 us` edge debounce.
   * **Electrical Power:** INA219 high-side current and bus voltage monitor (`I2C 0x40`) tracking load draw and supply brownouts.

2. **3-Spike Confirmation Filter (PLC Debounce Logic):**
   * Eliminates false nuisance shutdowns caused by transient electrical noise or momentary mechanical bumps.
   * Requires 3 consecutive out-of-envelope cycles (`WARN 1/3` -> `WARN 2/3` -> `FAULT ABORT`) before cutting L298N PWM drive and latching the 2000 Hz audio-visual alarm.

3. **3-Minute Circular RAM "Black-Box" Flight Recorder:**
   * Maintains a rolling 180-sample (3-minute @ 1 Hz) FIFO circular queue in ESP32 SRAM (`blackbox_buffer`) and flushes a forensic CSV (`failure_<reason>.csv`) to the SPI MicroSD card (`/sd`) *only* at the exact millisecond a 3-strike fault locks—preventing continuous flash-wear degradation.

4. **Dual-Node Zero-Router SCADA:**
   * **Wired Laptop Historian (`scada.py`):** Bidirectional JSON-over-UART (`115200 baud`) console featuring 4 live telemetry panels, 5-second rolling averages, automated CSV logging (`omni_guardian_telemetry.csv`), digital-twin fault injection sliders, and dynamic in-flight threshold reconfiguration (`LIM:KEY=VAL`).
   * **Standalone Wireless Mobile HMI (`http://192.168.4.1`):** Offline WPA2 Wi-Fi Access Point (`Omni-Guardian-SCADA`) serving a dependency-free HiDPI HTML5 Canvas dashboard with live charts and remote Start/Stop/Reset actuation.

---

## Complete Pin-to-Pin Physical Wiring Matrix

| Subsystem / Module | Module Pin Name | ESP32 Pin / Rail | Electrical & Functional Notes |
| :--- | :--- | :--- | :--- |
| **System Ground Bus** | All `GND` Pins | ESP32 `GND` | Common ground reference across ESP32, sensors, and L298N |
| **SSD1306 OLED (`0x3C`)** | `VCC` / `GND` / `SDA` / `SCL` | `3V3` / `GND` / `D21` / `D22` | Shared `I2C0` bus (`400 kHz`) |
| **MPU6050 (`0x68`)** | `VCC` / `GND` / `SDA` / `SCL` | `3V3` / `GND` / `D21` / `D22` | Shared `I2C0` bus (`AD0` left unconnected/LOW) |
| **INA219 (`0x40`)** | `VCC` / `GND` / `SDA` / `SCL` | `3V3` / `GND` / `D21` / `D22` | High-side series: Battery `+` to `VIN+`, `VIN-` to L298N `12V` |
| **MicroSD SPI Adapter** | `VCC` / `GND` | `5V (VIN)` / `GND` | FAT32 formatted MicroSD card (`<= 32 GB`) |
| **MicroSD SPI Data** | `SCK` / `MOSI` / `MISO` / `CS` | `D18` / `D23` / `D19` / `D5` | Hardware `SPI2` bus mounted to `/sd` |
| **L298N Motor Driver** | `IN1 (ENA)` / `IN2` / `GND` | `D27` (PWM) / `D14` / `GND` | `1 kHz` PWM drive & emergency fault cutoff |
| **IR Optical Tachometer** | `VCC` / `GND` / `OUT (DO)` | `3V3` / `GND` / `D32` | Hardware falling-edge interrupt (`3.25` pulse scaling) |
| **LM35 Temp Sensor** | `+Vs` / `Vout` / `GND` | `3V3` / `D35` / `GND` | Analog `ADC1` (`ATTN_0DB`, `10 mV/°C`) |
| **Piezo Alarm Buzzer** | `+` (Signal) / `-` (GND) | `D25` / `GND` | `2000 Hz` PWM warning chirp & fault alarm |
| **RGB Status LED** | `R` / `G` / `B` / `Cathode (-)` | `D26` / `D33` / `D13` / `GND` | Common cathode via `220 Ω` current-limiting resistors |

---

## Calibrated Operating Envelope

* **Nominal Motor Throttle:** `85% PWM` (Kickstart pulse assisted)
* **Constant-Speed Safe Window:** `200 RPM – 325 RPM` (Live-adjustable via SCADA GUI)
* **Thermal Ceiling:** `42.0 °C` (Live-adjustable via SCADA GUI)
* **Vibration Ceiling:** `10.0 g` (Live-adjustable via SCADA GUI)
* **Supply Voltage Window:** `5.20 V – 6.40 V` (`4.50 V` hardware brownout floor)
* **Over-Current Limit:** `320.0 mA`

---

## Documentation & Quick Start

* **Full Technical Specification & Summit Dossier:** View [`Omni-Guardian Technical Architecture & Summit Dossier.pdf`](Omni-Guardian Technical Architecture & Summit Dossier.pdf) in this repository.
* **ESP32 Firmware (`main.py`):** Flash MicroPython on ESP32 DevKit V1, ensure `ssd1306.py` is on the device, and upload `main.py`.
* **Desktop SCADA Console (`scada.py`):**
  ```bash
  pip install pyserial matplotlib
  python scada.py
