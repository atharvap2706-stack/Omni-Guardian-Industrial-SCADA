# Omni-Guardian System Architecture (v1.1.0)

## 1. Edge Telemetry & Control Loop (`firmware/main.py`)

The ESP32 DevKit V1 executes a single non-blocking loop using `select.poll()` so USB UART commands, offline HTTP requests, sensor polling, and fault protection never block one another:

1. **Socket & UART Poll (`10 ms` timeout):** Services incoming HTTP requests on port `80` and newline-delimited commands over `115200 baud` USB UART.
2. **25 Hz Vibration Burst (`40 ms`):** Polls the MPU6050 (`±8g`, `4096 LSB/g`) to track peak-to-peak 3-axis acceleration magnitude delta (`vib_max_g - vib_min_g`) and accumulate internal die temperature readings (`0x41`/`0x42`).
3. **Optical Tachometer IRQ (`D32`):** Captures falling-edge timestamps with a `15 ms` software debounce, 5-sample median filter, and exponential moving average (`alpha = 0.30`).
4. **1 Hz Deterministic Evaluation:** Reads INA219 voltage/current, evaluates the 3-strike fault state machine, updates the SSD1306 OLED, appends to both RAM ring buffers, and prints one JSON telemetry line to UART.

---

## 2. 3-Strike Fault State Machine

| State | RGB LED | Piezo Buzzer | Motor PWM | Trigger |
| :--- | :--- | :--- | :--- | :--- |
| `STOPPED` | Blue | Off | `0%` | Idle / `STOP` command |
| `NORMAL` | Green | Off | `pwm_pct` | Running within all safe limits |
| `WARN 1/3` | Yellow | 80 ms chirp | `pwm_pct` | 1st consecutive out-of-range tick |
| `WARN 2/3` | Yellow | 120 ms chirp | `pwm_pct` | 2nd consecutive out-of-range tick |
| `FAULT` | Flashing Red | Pulsing 2000 Hz | **`0%` (Latched)** | 3rd consecutive tick → SD dump + Manager Alert |

**Monitored Fault Codes:** `OVER_TEMP`, `HIGH_VIB`, `OVER_CURR`, `BROWNOUT`, `UNDER_RPM`, `OVER_RPM` (RPM checks activate after a `3.5 s` spin-up grace window).

---

## 3. Dual-Mode Manager & Team Notification Flow

Every node embeds `MACHINE_ID`, `MACHINE_NAME`, and `MACHINE_ZONE` in both live telemetry and fault alerts:

1. **Safety First:** On the 3rd strike, `set_motor(0)` cuts power immediately and `dump_blackbox()` writes `/sd/failure_<uptime>.csv` *before* any alert network call runs.
2. **Offline Local Broadcast (Always Active):** `emit_manager_alert()` increments `alert_seq`, stores the event in a 12-entry RAM log (`/api/alerts`), and attaches `last_alert` to `/api/data`. Connected phones immediately display a red fault banner and trigger optional Web Audio beeps, vibration, and browser notifications.
3. **Optional Remote Push (AP + STA Dual Mode):** When `STA_SSID` is configured and connected, `_dispatch_remote_alert()` posts the machine-tagged alert to `https://ntfy.sh/<NTFY_TOPIC>` and/or `WEBHOOK_URL` with a 4-second timeout so remote managers and team members are notified anywhere.

---

## 4. Web SCADA HTTP Endpoints (`192.168.4.1`)

To prevent ESP32 lwIP TCP buffer truncation on mobile browsers, `_send_all()` streams responses in `512 B` chunks using `select.poll(POLLOUT)` retries, and the HTML/CSS/JS payload is stored as four compact pure-ASCII byte chunks (`HTML_PARTS`).

| Endpoint | Method | Purpose |
| :--- | :--- | :--- |
| `/` or `/index.html` | `GET` | Mobile-first Web SCADA with 4 independent `<canvas>` charts, alert log & use cases |
| `/api/data` | `GET` | Latest 1 Hz telemetry JSON, active limits, `pwm_cfg`, and `last_alert` |
| `/api/hist` | `GET` | Up to 60 recent samples to preload all 4 graphs immediately on page load |
| `/api/alerts` | `GET` | Recent 12-entry Manager Alert Log + `alert_seq` |
| `/api/cmd?c=<CMD>` | `GET` | Executes any bidirectional control command |

---

## 5. Bidirectional Command Protocol (UART & `/api/cmd`)

| Command | Example | Effect |
| :--- | :--- | :--- |
| `START` / `STOP` / `RESET` | `RESET` | Starts motor, stops motor, or clears latched `FAULT` |
| `TEST_ALERT` | `TEST_ALERT` | Dispatches a demo manager alert to local phones & optional push |
| `PWM:<0-100>` | `PWM:85` | Updates target motor duty cycle |
| `LIM:<k=v,...>` | `LIM:temp=45,vib=10,curr=350` | Live-tunes safety limits (`temp`, `vib`, `curr`, `volt`, `rmin`, `rmax`, `toff`) |
| `IR:<k=v,...>` | `IR:ppr=3.25,deb=15,ema=0.3` | Live-tunes tachometer pulses/rev, debounce (ms), and EMA alpha |
| `ID:<k=v,...>` | `ID:id=MTR-02,name=Pump 2,zone=Bay B` | Updates machine identity shown on OLED and manager alerts |

---

## 6. CSV Forensics Schemas

* **MicroSD Edge Black-Box (`/sd/failure_<uptime>.csv` — 10 columns):** `t_s,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,state,reason`
* **Laptop Desktop SCADA Historian (`omni_guardian_telemetry.csv` — 14 columns):** `pc_timestamp,t_s,state,reason,strikes,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,sd_ok,sd_file`