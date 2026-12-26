# Beginner's Step-by-Step Build Guide

Welcome! You do **not** need prior SCADA or industrial engineering experience to build Omni-Guardian. Follow these 5 steps in order on **Windows, macOS, or Linux**.

---

## Step 1 — Gather Your Parts (Bill of Materials)

| Part | What It Does in Plain English | Qty |
| :--- | :--- | :---: |
| **ESP32 DevKit V1** (with USB data cable) | The "brain" — reads sensors, decides when to stop the motor, and hosts the phone web dashboard. | 1 |
| **L298N Motor Driver Module** | Safely switches battery power to the motor and cuts it to `0%` on a fault. | 1 |
| **Small DC Geared Motor + 3-Spoke Disc** | The test motor representing an industrial pump, fan, or robotic joint. | 1 |
| **AA Battery Pack** (4× or 6× AA cells) | Powers the motor through the L298N (keep fresh batteries handy). | 1 |
| **MPU6050 (GY-521) Module** | Measures motor shaking/vibration (`±8g`) and internal chip temperature. | 1 |
| **INA219 Current/Voltage Module** | Measures battery voltage (`V`), motor current (`mA`), and power (`W`). | 1 |
| **IR Optical Speed Sensor** | Counts disc spokes passing the beam to measure real shaft RPM. | 1 |
| **SSD1306 0.96" I2C OLED Display** | Shows live readings and fault codes right on the hardware. | 1 |
| **Piezo Buzzer (Passive or 2 kHz)** | Beeps softly on warnings and alarms continuously on a fault cutoff. | 1 |
| **RGB LED + 3× Resistors (220–330 Ω)** | Color-coded status light (Blue = Stopped, Green = Normal, Yellow = Warn, Red = Fault). | 1 |
| **MicroSD SPI Adapter + FAT32 MicroSD Card** | Acts like an airplane black box, saving the last 3 minutes of data before a fault. | 1 |
| **Breadboard & Jumper Wires** | Connects everything cleanly without soldering (for prototyping). | 1 set |

> **Tip on USB Cables:** Many phone charging cables are *charge-only* and lack data wires. Make sure your Micro-USB cable transfers data!

---

## Step 2 — Wire the Hardware Safely

> **Important:** Unplug the USB cable and remove the AA batteries **before** wiring or tightening screw terminals.

1. **Build the common ground (`GND`) rail first:** Connect **ESP32 `GND`**, **L298N `GND`**, **Battery `-`**, and every sensor's `GND` to the same breadboard ground rail.
2. **Connect the shared I2C bus (`D21` = SDA, `D22` = SCL):** Wire **MPU6050**, **INA219**, and **SSD1306 OLED** in parallel to `D21` (`SDA`), `D22` (`SCL`), `3.3V`, and `GND`.
3. **Connect the motor power path:**
   - Battery `+` → INA219 `VIN+`
   - INA219 `VIN-` → L298N `VCC` (12V/power input)
   - L298N `OUT3` & `OUT4` → DC motor leads
   - ESP32 `D27` → L298N `IN3` and ESP32 `D14` → L298N `IN4`
   - **Check the `ENB` jumper cap** on the L298N—it must be pushed firmly onto the two `ENB` pins.
4. **Connect the remaining sensors and alerts:**
   - IR Sensor `OUT` → `D32`
   - Piezo Buzzer `+` → `D25`
   - RGB LED (through 220–330 Ω resistors) → `D26` (R), `D33` (G), `D13` (B)
   - MicroSD SPI2 → `SCK D18`, `MOSI D23`, `MISO D19`, `CS D5`

See [`WIRING.md`](WIRING.md) and [`../media/diagrams/wiring_diagram.svg`](../media/diagrams/wiring_diagram.svg) for the visual pinout.

---

## Step 3 — Install MicroPython & Upload `main.py` (Works on Any OS)

1. Download and install **Thonny** from [thonny.org](https://thonny.org/).
2. Plug your ESP32 into your computer via USB.
   - If your computer doesn't detect the port, check [`OS_SERIAL_SETUP.md`](OS_SERIAL_SETUP.md) for Windows, macOS, and Linux driver instructions.
3. In Thonny: open **Tools → Options → Interpreter** (macOS: **Thonny → Settings → Interpreter**):
   - Select **MicroPython (ESP32)** and pick your USB port.
   - If MicroPython is not installed on your ESP32 yet, click **Install or update MicroPython (esptool)** right inside that window and follow the prompts.
4. Open `firmware/main.py` in Thonny, click **File → Save as... → MicroPython device**, and name it **`main.py`**.
5. *(Optional)* Upload `firmware/boot.py` as `boot.py` on the ESP32 too.
6. Press the physical **EN / Reset** button on the ESP32.
   - **Success check:** The RGB LED turns **blue**, the OLED displays `OG: STOPPED` and `192.168.4.1`, and Thonny's Shell prints one JSON telemetry line every second.

---

## Step 4 — Test Your Dashboards

### A. Phone / Tablet Offline Web HMI (Fastest Check)
1. Open your phone's Wi-Fi settings and join **`Omni-Guardian-AP`** (default password: `mach360og`).
2. Tap **Stay connected** if asked about no internet access.
3. Open your browser and visit **`http://192.168.4.1`**.
4. You should see the top badge turn green **`LIVE`**, 4 live graphs appear, and **START / STOP / RESET** buttons ready.

### B. Desktop Python SCADA (`scada/scada_v3.py`)
1. **Close Thonny first** (only one program can hold a USB serial port at a time).
2. Open Terminal (macOS/Linux) or PowerShell/Command Prompt (Windows) inside the `scada/` folder:
   ```bash
   python -m venv .venv
   ```
   Activate it:
   - **Windows PowerShell:** `.venv\Scripts\Activate.ps1`
   - **Windows CMD:** `.venv\Scripts\activate.bat`
   - **macOS / Linux:** `source .venv/bin/activate`
3. Install the two libraries and run:
   ```bash
   pip install -r requirements.txt
   python scada_v3.py
   ```
4. Pick your ESP32 port from the top-right dropdown and click **Connect**.

---

## Step 5 — Run Your First Safe Fault Demo

1. Insert fresh AA batteries and keep fingers clear of the spinning rotor disc.
2. Click **START** (on either your phone or desktop SCADA).
   - The motor spins up, LED turns **green**, and live RPM, temperature, vibration, current, and voltage appear.
3. **Test spike filtering (1-strike warning):** Gently tap the sensor deck once. You should hear one brief chirp and see **`WARN 1/3`**, then watch it automatically recover to **`NORMAL`** without shutting off.
4. **Test autonomous cutoff (3-strike fault):** Sustain a gentle shake (or temporarily lower a threshold like `Max Temp` or `Max Vib` in the **Limits** tab) for 3 seconds.
   - On strike 3, PWM drops to **`0%`**, the LED pulses **red**, the buzzer pulses, and the MicroSD saves `/sd/failure_<uptime>.csv`.
5. Restore normal conditions, click **RESET** (LED returns to **blue** `STOPPED`), and inspect your saved CSV files on the MicroSD card and in `scada/omni_guardian_telemetry.csv`!
