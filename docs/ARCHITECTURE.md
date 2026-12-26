# System Architecture & Data Schemas

## 1. Closed-Loop Edge Pipeline

```text
[MPU6050 0x68]  --I2C 100kHz-->\
[INA219  0x40]  --I2C 100kHz--> [ESP32 DevKit V1] --> [L298N Ch. B Cutoff (D27/D14)]
[IR Tach D32]   --GPIO IRQ---->/    (MicroPython) --> [OLED 0x3C | RGB | Buzzer D25]
                                        |          --> [MicroSD SPI2 Black-Box]
                                        +------------> [Desktop SCADA UART 115200]
                                        +------------> [Offline Web HMI 192.168.4.1]
```

## 2. Signal Filtering Pipeline

- **Optical Tachometer (`D32`):** Falling-edge IRQ → `15 ms` (`15000 µs`) debounce → 5-sample median spike rejection → EMA smoothing (`α = 0.30`) → scale by `ppr` (`3.25` default) → `1500 ms` stall timeout to `0 RPM`.
- **MPU6050 (`0x68`, `±8g`, `4096 LSB/g`):** `40 ms` (~25 Hz) burst polling captures peak-to-peak vector delta (`max(g) - min(g)`) to catch brief jolts, plus averaged internal die temperature (`0x41`/`0x42` + `temp_offset`).
- **INA219 (`0x40`):** `100 kHz` I2C read of bus voltage (`0x02`) and shunt voltage (`0x01`, `0.1 Ω` shunt).

## 3. 3-Strike Fault State Machine

![3-Strike Fault Confirmation Engine](../media/diagrams/fault_engine.svg)

| Fault Code | Default Limit | Active When |
| :--- | :--- | :--- |
| `OVER_TEMP` | `temp > 42.0 °C` | Running or stopped (`MONITOR_WHEN_STOPPED = True`) |
| `HIGH_VIB` | `vib > 10.0 g` | Running or stopped |
| `OVER_CURR` | `curr > 320.0 mA` | Running or stopped |
| `BROWNOUT` | `0.5 V < volt < 4.50 V` | Running or stopped |
| `UNDER_RPM` | `rpm < 200.0` | Running (after `3.5 s` spin-up grace window) |
| `OVER_RPM` | `rpm > 325.0` | Running (after `3.5 s` spin-up grace window) |

## 4. UART JSON Telemetry Schema (`115200 baud`, `1 Hz`)

```json
{
  "t": 42,
  "state": "NORMAL",
  "reason": "NONE",
  "strikes": 0,
  "rpm": 265.4,
  "temp": 31.8,
  "vib": 1.12,
  "volt": 5.42,
  "curr": 148.0,
  "pwr": 0.80,
  "pwm": 85,
  "sd": true,
  "sd_file": "",
  "ip": "192.168.4.1",
  "errs": []
}
```

## 5. Dual CSV Logging Schemas

### A. MicroSD Black-Box Dump (`/sd/failure_<uptime>.csv`)
Written automatically by `firmware/main.py` the moment a 3-strike `FAULT` latches (up to 180 seconds of pre-failure history):
```text
t_s,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,state,reason
```

### B. Laptop / Desktop SCADA Historian (`omni_guardian_telemetry.csv`)
Appended continuously at `1 Hz` by `scada/scada_v3.py` (toggleable in the **Log** tab):
```text
pc_timestamp,t_s,state,reason,strikes,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,sd_ok,sd_file
```

## 6. Bidirectional Commands (USB UART & HTTP `/api/cmd?c=...`)

| Command | Effect |
| :--- | :--- |
| `START` | Starts motor unless latched in `FAULT` |
| `STOP` | Stops motor cleanly and clears active warnings |
| `RESET` | Clears latched `FAULT`, silences buzzer, returns to `STOPPED` |
| `PWM:<30..100>` | Sets motor PWM duty cycle (`%`) |
| `LIM:temp=42,vib=10,curr=320,volt=4.5,rmin=200,rmax=325,toff=0` | Updates fault thresholds live |
| `IR:ppr=3.25,deb=15,ema=0.30` | Updates IR tachometer calibration live |

## 7. Offline Web HMI Endpoints (`http://192.168.4.1`)

- `GET /` — Responsive mobile-first HTML5 dashboard (streamed in `1024 B` chunks so mobile browsers never receive truncated JS)
- `GET /api/data` — Latest live telemetry JSON + active limits + `pwm_cfg`
- `GET /api/hist` — Up to `60` recent samples so all 4 charts populate immediately on load
- `GET /api/cmd?c=...` — Executes command and returns JSON `{"reply": "..."}`
