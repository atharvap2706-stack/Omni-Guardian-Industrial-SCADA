# Cross-Platform USB Serial Setup (Windows, macOS & Linux)

Most ESP32 DevKit V1 boards use a **CP2102** (Silicon Labs) or **CH340** USB-to-serial chip. Follow the section for your operating system if your ESP32 does not show up in Thonny or `scada/scada_v3.py`.

> **First universal check (all OSes):** Make sure you are using a **USB data cable**, not a charge-only cable, and close Thonny before opening `scada_v3.py` (only one app can use the serial port at a time).

---

## Windows (10 / 11)

1. Plug in the ESP32 and open **Device Manager → Ports (COM & LPT)**.
2. Look for a port such as **`Silicon Labs CP210x USB to UART Bridge (COM3)`** or **`USB-SERIAL CH340 (COM4)`**.
3. If you see a yellow warning triangle (or no port appears):
   - Install the official **CP210x Universal Windows Driver** from Silicon Labs (or the WCH **CH340** driver if your board has a CH340 chip).
   - Unplug and reconnect the ESP32.
4. In `scada_v3.py`, click **Refresh** and select your `COMx` port.

---

## macOS

1. Plug in the ESP32 and check available ports in Terminal:
   ```bash
   ls /dev/cu.*
   ```
2. Look for `/dev/cu.SLAB_USBtoUART`, `/dev/cu.usbserial-*`, or `/dev/cu.wchusbserial*`.
3. If none appear:
   - Install the official **Silicon Labs CP210x VCP Driver for macOS** (or CH340 driver).
   - Open **System Settings → Privacy & Security** and allow the system extension if macOS prompts you, then reconnect the USB cable.
4. In `scada_v3.py`, click **Refresh** and select the `/dev/cu.*` port.

---

## Linux (Ubuntu, Linux Mint, Debian, Fedora, Arch)

1. **Grant serial port permission** by adding your user to the serial group:
   - Ubuntu / Mint / Debian:
     ```bash
     sudo usermod -aG dialout "$USER"
     ```
   - Arch / Manjaro:
     ```bash
     sudo usermod -aG uucp "$USER"
     ```
   Log out and back in (or reboot) once for the change to take effect.
2. **Check if `brltty` grabbed a CP2102 / CH340 board** (common on Ubuntu/Mint):
   ```bash
   sudo dmesg | grep -i -E "cp210|ch34|brltty|ttyUSB"
   ```
   If `brltty` claims and disconnects your ESP32—and you do not use a Braille display—remove it (`sudo apt remove brltty`) and replug the USB cable.
3. Verify the port exists:
   ```bash
   ls -l /dev/ttyUSB* /dev/ttyACM* 2>/dev/null
   ```
4. In `scada_v3.py`, click **Refresh** and select `/dev/ttyUSB0` (or `/dev/ttyUSB1`).

---

## Automatic Reset Prevention (All Operating Systems)

`scada/scada_v3.py` sets `ser.dtr = False` and `ser.rts = False` **before** calling `ser.open()`. This keeps the ESP32 running smoothly without accidentally resetting or entering bootloader mode when the desktop console connects.
