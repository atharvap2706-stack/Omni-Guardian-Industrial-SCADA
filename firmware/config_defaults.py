# Omni-Guardian — Reference Default Configuration
# Note: firmware/main.py is completely standalone so uploading main.py
# alone to your ESP32 works with zero extra files. This file mirrors the
# pin numbers and default limits for easy reading.

AP_SSID = "Omni-Guardian-AP"
AP_PASS = "mach360og"  # Demo default; change before non-bench deployment
AP_IP = "192.168.4.1"

RGB_ACTIVE_LOW = False
MONITOR_WHEN_STOPPED = True
SPINUP_GRACE_MS = 3500
MAX_BLACKBOX_ROWS = 180
MAX_WEB_HIST = 60
DEFAULT_PWM_PCT = 85

I2C_FREQ_HZ = 100000
I2C_SDA_PIN = 21
I2C_SCL_PIN = 22
MPU_ADDR = 0x68
INA_ADDR = 0x40
OLED_ADDR = 0x3C

PIN_MOTOR_PWM_IN3 = 27
PIN_MOTOR_DIR_IN4 = 14
PIN_IR_TACH = 32
PIN_BUZZER = 25
PIN_RGB_R = 26
PIN_RGB_G = 33
PIN_RGB_B = 13
PIN_SD_SCK = 18
PIN_SD_MOSI = 23
PIN_SD_MISO = 19
PIN_SD_CS = 5

DEFAULT_LIMITS = {
    "temp_max": 42.0,     # deg C (MPU6050 internal die temperature)
    "temp_offset": 0.0,   # deg C trim offset
    "vib_max": 10.0,      # g peak-to-peak across 40 ms burst window
    "curr_max": 320.0,    # mA
    "volt_min": 4.50,     # V (evaluated when volt > 0.5 V)
    "rpm_min": 200.0,     # RPM (active after spin-up grace window)
    "rpm_max": 325.0,     # RPM
    "ppr": 3.25,          # pulses per revolution (calibrated rotor wheel)
    "ir_deb_ms": 15.0,    # falling-edge debounce in ms
    "ir_ema": 0.30,       # EMA smoothing factor alpha
    "pwm_pct": DEFAULT_PWM_PCT,
}
