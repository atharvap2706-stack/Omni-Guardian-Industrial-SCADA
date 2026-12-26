# Omni-Guardian — Optional ESP32 MicroPython boot.py
# Keeps USB serial output clean at 115200 baud with no extra startup debug noise.
import esp
import gc

esp.osdebug(None)
gc.collect()
