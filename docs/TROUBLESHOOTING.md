# Troubleshooting Checklist

## 1. Motor Was Spinning Earlier, Now Won't Spin
1. **Check for a latched `FAULT`:** Look at `"state"` and `"reason"` in `scada_v3.py`, the OLED, or `http://192.168.4.1`. Any latched fault blocks `START` until you resolve the trigger and send **`RESET`**.
2. **Check AA battery voltage under load:** The L298N drops ~1.5–2 V internally. Weak batteries can still light the OLED while dipping under `4.50 V` (`BROWNOUT`) the instant the motor starts.
3. **Check `ENB` jumper & common `GND`:** Verify the `ENB` cap is pushed firmly onto both pins, `D27 → IN3`, `D14 → IN4`, `OUT3`/`OUT4` clamp bare copper wire, and **ESP32 `GND` + L298N `GND` + Battery `-`** are tied together.
4. **Run a 2-second direct test in Thonny** *(close `scada_v3.py` first and keep fingers clear of the rotor)*:
   ```python
   from machine import Pin, PWM
   in4 = Pin(14, Pin.OUT); in4.value(0)
   in3 = PWM(Pin(27), freq=1000); in3.duty(1023)
   # Stop immediately right after testing:
   in3.duty(0)
   ```
   - **Spins here:** Hardware is healthy — check which fault threshold or state in `main.py` is blocking `START`.
   - **Still dead:** Check fresh batteries, `ENB` cap, common `GND`, INA219 `VIN+`/`VIN-` path, and motor wire joints.

## 2. Phone Web Dashboard (`192.168.4.1`) Has Blank Graphs or Won't Load
1. Type **`http://192.168.4.1`** explicitly (do **not** use `https://`).
2. When Android/iOS warns *"No Internet connection"*, tap **Stay connected** so the phone doesn't route requests over mobile data.
3. Scroll to the bottom red **`DIAGNOSTICS / ERRORS`** box — it reports the exact cause:
   - `HW: MPU: 0x68 not found` / `INA: 0x40 not found` / `OLED: 0x3C not found` → check `D21`/`D22` I2C wiring and `3.3V`/`GND`.
   - `HW: SD: Not mounted` → verify the MicroSD card is FAT32-formatted and wired to `D18`/`D23`/`D19`/`D5`.
   - `Fetch: Timeout` → reconnect to `Omni-Guardian-AP` and confirm `main.py` is running on the ESP32.

## 3. Desktop SCADA (`scada_v3.py`) Cannot Find or Open the ESP32 Port
- Close **Thonny** (or any serial monitor) before clicking **Connect**.
- Swap to a known **USB data cable** (avoid charge-only cables).
- Follow the driver & permission steps for Windows, macOS, or Linux in [`OS_SERIAL_SETUP.md`](OS_SERIAL_SETUP.md).
