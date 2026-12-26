# Omni-Guardian Edge Node -- main.py (ESP32 MicroPython)
# Team Mach-360 | Offline Wi-Fi SCADA (192.168.4.1) + 115200-baud UART JSON
# Features:
#   - 4-Parameter Edge Sensing (MPU6050 +/-8g + Die Temp, INA219, IR Optical Tach)
#   - 3-Strike Fault Engine (STOPPED -> NORMAL -> WARN 1/3 -> WARN 2/3 -> FAULT)
#   - 180 s Rolling RAM Buffer -> MicroSD /sd/failure_<uptime>.csv Black-Box Dump
#   - Bulletproof Chunked HTTP Server (POLLOUT-safe) -> All 4 Mobile Graphs Guaranteed
#   - Dual-Mode Manager Fault Alerts (Local AP Instant Broadcast + Optional ntfy/Webhook Push)
#   - Built-in Real-Life Industrial Use Cases Panel on the Web SCADA
#
# Hardware Pin Map (ESP32 DevKit V1):
#   L298N Ch. B : D27 PWM -> IN3, D14 DIR -> IN4 (OUT3/OUT4 motor, ENB jumper ON)
#   IR Tach     : D32 IRQ (falling edge, PULL_UP)
#   I2C Bus     : SDA D21, SCL D22 @ 100 kHz
#                 MPU6050 (0x68) vibration +/-8g + internal die temp (0x41/0x42)
#                 INA219  (0x40) bus voltage + current (0.1 ohm shunt)
#                 SSD1306 (0x3C) 128x64 OLED
#   Buzzer      : D25 PWM (2000 Hz)
#   RGB LED     : D26 (R), D33 (G), D13 (B)
#   MicroSD SPI2: SCK D18, MOSI D23, MISO D19, CS D5

import gc
import math
import os
import select
import socket
import struct
import sys
import time
import framebuf
import machine
import network
from machine import I2C, PWM, Pin

try:
    import ujson as json
except ImportError:
    import json

try:
    import urequests as requests
except ImportError:
    requests = None

# -- Machine Identity (Appears in Manager Alerts & Dashboards) -------------
MACHINE_ID = "MTR-01"
MACHINE_NAME = "Industrial Motor #1"
MACHINE_ZONE = "Shop Floor - Bay A"

# -- Offline Local Wi-Fi Access Point (Always Active) ----------------------
AP_SSID = "Omni-Guardian-AP"
AP_PASS = "mach360og"  # Minimum 8 chars for WPA2; change outside bench demos
AP_IP = "192.168.4.1"

# -- Optional Internet Push Notifications (Manager & Team Phones Anywhere) -
# Leave STA_SSID = "" to run 100% offline (local AP phone alerts still work!).
# To push notifications to managers' phones over the internet:
#   1. Fill in your router / mobile hotspot Wi-Fi credentials (STA_SSID, STA_PASS).
#   2. Install the free "ntfy" app on manager/team phones, subscribe to a
#      private random topic (e.g. "og-mach360-7x9k2p"), and put it in NTFY_TOPIC.
#      (Or paste a Discord / Slack / custom webhook into WEBHOOK_URL.)
STA_SSID = ""
STA_PASS = ""
NTFY_TOPIC = ""
WEBHOOK_URL = ""

# -- Safety & Telemetry Defaults -------------------------------------------
RGB_ACTIVE_LOW = False       # Set True only for common-anode RGB LEDs
MONITOR_WHEN_STOPPED = True  # Check temp/vib/curr/brownout even while idle
SPINUP_GRACE_MS = 3500       # Ignore RPM bounds for 3.5 s after START
MAX_BLACKBOX_ROWS = 180      # 3-minute rolling RAM buffer for MicroSD dump
MAX_WEB_HIST = 60            # 60 s chart preload for mobile browsers
MAX_ALERTS = 12              # Recent alert log kept in RAM
DEFAULT_PWM_PCT = 85

CFG = {
    "temp_max": 42.0,
    "temp_offset": 0.0,
    "vib_max": 10.0,
    "curr_max": 320.0,
    "volt_min": 4.50,
    "rpm_min": 200.0,
    "rpm_max": 325.0,
    "ppr": 3.25,
    "ir_deb_ms": 15.0,
    "ir_ema": 0.30,
    "pwm_pct": DEFAULT_PWM_PCT,
}
IR_DEB_US = int(CFG["ir_deb_ms"] * 1000)

# -- Hardware Pins & I2C Addresses -----------------------------------------
MPU_ADDR = 0x68
INA_ADDR = 0x40
OLED_ADDR = 0x3C

motor_in4 = Pin(14, Pin.OUT)
motor_in4.value(0)
motor_in3 = PWM(Pin(27), freq=1000, duty=0)

buzzer = PWM(Pin(25), freq=2000, duty=0)

led_r = Pin(26, Pin.OUT)
led_g = Pin(33, Pin.OUT)
led_b = Pin(13, Pin.OUT)

ir_pin = Pin(32, Pin.IN, Pin.PULL_UP)

# -- System State & Buffers ------------------------------------------------
STATE_STOPPED = "STOPPED"
STATE_NORMAL = "NORMAL"
STATE_WARN1 = "WARN 1/3"
STATE_WARN2 = "WARN 2/3"
STATE_FAULT = "FAULT"

sys_state = STATE_STOPPED
fault_reason = "NONE"
strikes = 0
motor_running = False
motor_start_ms = 0
current_pwm = 0
buzzer_off_ms = 0
buzzer_fault_toggle_ms = 0
buzzer_fault_on = False

boot_ms = time.ticks_ms()
hw_errors = {}
sd_ok = False
last_sd_file = ""

alert_seq = 0
alerts_log = []
last_alert = None
notify_status = "LOCAL AP READY"
sta_if = None

last_telem = {
    "t": 0,
    "state": STATE_STOPPED,
    "reason": "NONE",
    "strikes": 0,
    "rpm": 0.0,
    "temp": 0.0,
    "vib": 0.0,
    "volt": 0.0,
    "curr": 0.0,
    "pwr": 0.0,
    "pwm": 0,
    "sd": False,
    "sd_file": "",
    "ip": AP_IP,
    "errs": [],
    "machine_id": MACHINE_ID,
    "machine_name": MACHINE_NAME,
    "zone": MACHINE_ZONE,
    "alert_seq": 0,
    "notify_status": notify_status,
}

blackbox = []  # Rolling 180 s buffer for /sd/failure_*.csv
web_hist = []  # Rolling 60 s buffer for mobile HTML5 charts


# -- Hardware Control Helpers ----------------------------------------------
def set_rgb(r, g, b):
    if RGB_ACTIVE_LOW:
        r, g, b = 1 - r, 1 - g, 1 - b
    led_r.value(r)
    led_g.value(g)
    led_b.value(b)


def set_motor(pct):
    global current_pwm
    pct = max(0, min(100, int(pct)))
    current_pwm = pct
    motor_in4.value(0)
    motor_in3.duty(int(pct * 1023 // 100) if pct > 0 else 0)


def chirp(ms=80):
    global buzzer_off_ms
    buzzer.duty(512)
    buzzer_off_ms = time.ticks_add(time.ticks_ms(), ms)


def update_indicators(now_ms):
    global buzzer_off_ms, buzzer_fault_toggle_ms, buzzer_fault_on
    if sys_state == STATE_FAULT:
        if time.ticks_diff(now_ms, buzzer_fault_toggle_ms) >= 450:
            buzzer_fault_toggle_ms = now_ms
            buzzer_fault_on = not buzzer_fault_on
            buzzer.duty(512 if buzzer_fault_on else 0)
            set_rgb(1 if buzzer_fault_on else 0, 0, 0)
        return

    if buzzer_off_ms and time.ticks_diff(now_ms, buzzer_off_ms) >= 0:
        buzzer.duty(0)
        buzzer_off_ms = 0

    if sys_state == STATE_STOPPED:
        set_rgb(0, 0, 1)
    elif sys_state == STATE_NORMAL:
        set_rgb(0, 1, 0)
    elif sys_state in (STATE_WARN1, STATE_WARN2):
        set_rgb(1, 1, 0)


def start_motor():
    global motor_running, motor_start_ms, sys_state, strikes, fault_reason
    if sys_state == STATE_FAULT:
        return False
    motor_running = True
    motor_start_ms = time.ticks_ms()
    sys_state = STATE_NORMAL
    strikes = 0
    fault_reason = "NONE"
    set_motor(CFG["pwm_pct"])
    return True


def stop_motor():
    global motor_running, sys_state, strikes
    motor_running = False
    set_motor(0)
    if sys_state != STATE_FAULT:
        sys_state = STATE_STOPPED
        strikes = 0


def reset_fault():
    global motor_running, sys_state, strikes, fault_reason, buzzer_fault_on
    motor_running = False
    set_motor(0)
    buzzer.duty(0)
    buzzer_fault_on = False
    strikes = 0
    fault_reason = "NONE"
    sys_state = STATE_STOPPED
    set_rgb(0, 0, 1)


# -- Manager & Team Notification Engine ------------------------------------
def _dispatch_remote_alert(al):
    global notify_status
    if not (NTFY_TOPIC or WEBHOOK_URL):
        notify_status = "LOCAL AP ALERT SENT"
        return
    if sta_if is None or not sta_if.isconnected():
        notify_status = "LOCAL AP SENT (NO INTERNET)"
        return
    if requests is None:
        notify_status = "LOCAL AP SENT (NO UREQUESTS)"
        return

    title = "[{}] {} - {}".format(al["machine_id"], al["level"], al["reason"])
    body = al["msg"]
    sent_any = False
    gc.collect()  # Free heap before optional HTTPS handshake

    if NTFY_TOPIC:
        resp = None
        try:
            url = "https://ntfy.sh/" + NTFY_TOPIC.strip().lstrip("/")
            hdrs = {
                "Title": title,
                "Priority": "urgent" if al["level"] == "FAULT" else "high",
                "Tags": "rotating_light,warning",
            }
            resp = requests.post(url, data=body.encode("utf-8"), headers=hdrs, timeout=4)
            sent_any = 200 <= resp.status_code < 300
        except Exception as e:
            notify_status = "NTFY ERR: " + str(e)[:28]
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    if WEBHOOK_URL:
        resp = None
        try:
            payload = json.dumps({
                "content": "**{}**\n{}".format(title, body),
                "text": "{}\n{}".format(title, body),
                "machine_id": al["machine_id"],
                "machine_name": al["machine_name"],
                "zone": al["zone"],
                "reason": al["reason"],
            })
            resp = requests.post(
                WEBHOOK_URL.strip(),
                data=payload.encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=4,
            )
            if 200 <= resp.status_code < 300:
                sent_any = True
        except Exception as e:
            notify_status = "WEBHOOK ERR: " + str(e)[:26]
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    if sent_any:
        notify_status = "PUSH + LOCAL ALERT SENT"
    gc.collect()


def emit_manager_alert(level, reason, rpm, temp, vib, volt, curr, sd_path=""):
    global alert_seq, last_alert
    alert_seq += 1
    up_s = time.ticks_diff(time.ticks_ms(), boot_ms) // 1000
    msg = (
        "{} on {} ({} | {}): {} | "
        "RPM:{:.0f} Temp:{:.1f}C Vib:{:.2f}g {:.2f}V {:.0f}mA"
    ).format(level, MACHINE_ID, MACHINE_NAME, MACHINE_ZONE, reason, rpm, temp, vib, volt, curr)
    if sd_path:
        msg += " | SD:" + sd_path

    al = {
        "seq": alert_seq,
        "t": up_s,
        "level": level,
        "machine_id": MACHINE_ID,
        "machine_name": MACHINE_NAME,
        "zone": MACHINE_ZONE,
        "reason": reason,
        "rpm": round(rpm, 1),
        "temp": round(temp, 1),
        "vib": round(vib, 2),
        "volt": round(volt, 2),
        "curr": round(curr, 1),
        "sd_file": sd_path,
        "msg": msg,
    }
    last_alert = al
    alerts_log.insert(0, al)
    if len(alerts_log) > MAX_ALERTS:
        alerts_log.pop()

    # Safety cutoff and SD dump already finished before any network call
    _dispatch_remote_alert(al)


# -- Minimal Built-in SSD1306 128x64 OLED Driver ---------------------------
class SSD1306(framebuf.FrameBuffer):
    def __init__(self, i2c, addr=0x3C, w=128, h=64):
        self.i2c = i2c
        self.addr = addr
        self.w = w
        self.h = h
        self.pages = h // 8
        self.buf = bytearray(self.pages * w)
        super().__init__(self.buf, w, h, framebuf.MONO_VLSB)
        self._init()

    def _cmd(self, c):
        self.i2c.writeto_mem(self.addr, 0x00, bytes((c,)))

    def _init(self):
        for c in (
            0xAE, 0x20, 0x00, 0x40, 0xA1, 0xA8, 0x3F, 0xC8,
            0xD3, 0x00, 0xDA, 0x12, 0xD5, 0x80, 0xD9, 0xF1,
            0xDB, 0x40, 0xA4, 0xA6, 0x8D, 0x14, 0xAF,
        ):
            self._cmd(c)
        self.fill(0)
        self.show()

    def show(self):
        for c in (0x21, 0, self.w - 1, 0x22, 0, self.pages - 1):
            self._cmd(c)
        self.i2c.writeto_mem(self.addr, 0x40, self.buf)


# -- I2C & Sensor Initialization -------------------------------------------
i2c = I2C(0, scl=Pin(22), sda=Pin(21), freq=100000)
found_i2c = i2c.scan()

mpu_ok = False
ina_ok = False
oled = None

if MPU_ADDR in found_i2c:
    try:
        i2c.writeto_mem(MPU_ADDR, 0x6B, b"\x00")  # Wake MPU6050
        i2c.writeto_mem(MPU_ADDR, 0x1C, b"\x10")  # +/-8g (4096 LSB/g)
        mpu_ok = True
    except Exception as e:
        hw_errors["MPU"] = str(e)
else:
    hw_errors["MPU"] = "0x68 not found"

if INA_ADDR in found_i2c:
    try:
        i2c.writeto_mem(INA_ADDR, 0x00, b"\x39\x9F")  # 32V, 320mV PGA, 12-bit cont.
        i2c.writeto_mem(INA_ADDR, 0x05, b"\x10\x00")  # Cal for 0.1 ohm, 0.1 mA LSB
        ina_ok = True
    except Exception as e:
        hw_errors["INA"] = str(e)
else:
    hw_errors["INA"] = "0x40 not found"

if OLED_ADDR in found_i2c:
    try:
        oled = SSD1306(i2c, OLED_ADDR)
    except Exception as e:
        hw_errors["OLED"] = str(e)
else:
    hw_errors["OLED"] = "0x3C not found"

# -- MicroSD SPI2 Mount ----------------------------------------------------
try:
    sd = machine.SDCard(
        slot=2, sck=Pin(18), mosi=Pin(23), miso=Pin(19), cs=Pin(5)
    )
    os.mount(sd, "/sd")
    sd_ok = True
except Exception:
    sd_ok = False
    hw_errors["SD"] = "Not mounted"


def dump_blackbox():
    global last_sd_file
    if not sd_ok:
        hw_errors["SD"] = "No card on fault dump"
        return ""
    try:
        up_s = time.ticks_diff(time.ticks_ms(), boot_ms) // 1000
        fname = "/sd/failure_{}.csv".format(up_s)
        with open(fname, "w") as f:
            f.write("t_s,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,state,reason\n")
            for row in blackbox:
                f.write("{},{:.1f},{:.1f},{:.2f},{:.2f},{:.1f},{:.2f},{},{},{}\n".format(*row))
        last_sd_file = fname
        hw_errors.pop("SD", None)
        return fname
    except Exception as e:
        hw_errors["SD"] = "Write failed: " + str(e)
        return ""


# -- Sensor Read Functions -------------------------------------------------
vib_min_g = None
vib_max_g = None
temp_acc = 0.0
temp_cnt = 0


def poll_mpu_burst():
    global vib_min_g, vib_max_g, temp_acc, temp_cnt
    if not mpu_ok:
        return
    try:
        raw = i2c.readfrom_mem(MPU_ADDR, 0x3B, 14)
        vals = struct.unpack(">hhhhhhh", raw)
        ax = vals[0] / 4096.0
        ay = vals[1] / 4096.0
        az = vals[2] / 4096.0
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        if vib_min_g is None or mag < vib_min_g:
            vib_min_g = mag
        if vib_max_g is None or mag > vib_max_g:
            vib_max_g = mag
        temp_c = vals[3] / 340.0 + 36.53 + CFG["temp_offset"]
        temp_acc += temp_c
        temp_cnt += 1
        hw_errors.pop("MPU_RD", None)
    except Exception as e:
        hw_errors["MPU_RD"] = str(e)


def read_ina():
    if not ina_ok:
        return 0.0, 0.0
    try:
        b_raw = i2c.readfrom_mem(INA_ADDR, 0x02, 2)
        bus_u16 = struct.unpack(">H", b_raw)[0]
        volt_v = (bus_u16 >> 3) * 0.004

        s_raw = i2c.readfrom_mem(INA_ADDR, 0x01, 2)
        shunt_s16 = struct.unpack(">h", s_raw)[0]
        curr_ma = abs(shunt_s16 * 0.1)  # 10 uV LSB / 0.1 ohm = 0.1 mA LSB
        if curr_ma < 0.5:
            curr_ma = 0.0
        hw_errors.pop("INA_RD", None)
        return volt_v, curr_ma
    except Exception as e:
        hw_errors["INA_RD"] = str(e)
        return 0.0, 0.0


# -- IR Optical Tachometer IRQ ---------------------------------------------
ir_dts = [0] * 5
ir_idx = 0
ir_cnt = 0
ir_last_us = 0
ema_rpm = 0.0


def _ir_isr(_pin):
    global ir_idx, ir_cnt, ir_last_us
    now = time.ticks_us()
    dt = time.ticks_diff(now, ir_last_us)
    if dt >= IR_DEB_US:
        if ir_last_us != 0 and dt < 2000000:
            ir_dts[ir_idx] = dt
            ir_idx = (ir_idx + 1) % 5
            if ir_cnt < 5:
                ir_cnt += 1
        ir_last_us = now


ir_pin.irq(trigger=Pin.IRQ_FALLING, handler=_ir_isr)


def calc_rpm():
    global ema_rpm
    irq_state = machine.disable_irq()
    cnt = ir_cnt
    last_u = ir_last_us
    dts = [ir_dts[i] for i in range(cnt)]
    machine.enable_irq(irq_state)

    if cnt == 0 or last_u == 0 or time.ticks_diff(time.ticks_us(), last_u) > 1500000:
        ema_rpm = 0.0
        return 0.0

    dts.sort()
    med_dt = dts[len(dts) // 2]
    if med_dt <= 0:
        return ema_rpm
    ppr = CFG["ppr"] if CFG["ppr"] > 0.1 else 3.25
    raw_rpm = (60000000.0 / med_dt) / ppr
    alpha = CFG["ir_ema"]
    if ema_rpm == 0.0:
        ema_rpm = raw_rpm
    else:
        ema_rpm = alpha * raw_rpm + (1.0 - alpha) * ema_rpm
    return ema_rpm


# -- Fault Evaluation (3-Strike State Machine) -----------------------------
def evaluate_faults(rpm, temp, vib, volt, curr, now_ms):
    global sys_state, strikes, fault_reason, motor_running
    if sys_state == STATE_FAULT:
        return

    check_active = motor_running or MONITOR_WHEN_STOPPED
    triggered = None

    if check_active:
        if mpu_ok and temp > CFG["temp_max"]:
            triggered = "OVER_TEMP"
        elif mpu_ok and vib > CFG["vib_max"]:
            triggered = "HIGH_VIB"
        elif ina_ok and curr > CFG["curr_max"]:
            triggered = "OVER_CURR"
        elif ina_ok and volt > 0.5 and volt < CFG["volt_min"]:
            triggered = "BROWNOUT"

    if triggered is None and motor_running:
        if time.ticks_diff(now_ms, motor_start_ms) >= SPINUP_GRACE_MS:
            if rpm < CFG["rpm_min"]:
                triggered = "UNDER_RPM"
            elif rpm > CFG["rpm_max"]:
                triggered = "OVER_RPM"

    if triggered is not None:
        strikes += 1
        fault_reason = triggered
        if strikes == 1:
            sys_state = STATE_WARN1
            chirp(80)
        elif strikes == 2:
            sys_state = STATE_WARN2
            chirp(120)
        else:
            strikes = 3
            sys_state = STATE_FAULT
            motor_running = False
            set_motor(0)
            sd_path = dump_blackbox()
            emit_manager_alert("FAULT", triggered, rpm, temp, vib, volt, curr, sd_path)
    else:
        strikes = 0
        fault_reason = "NONE"
        sys_state = STATE_NORMAL if motor_running else STATE_STOPPED


def update_oled(d):
    if oled is None:
        return
    try:
        oled.fill(0)
        oled.text("{} {}".format(MACHINE_ID[:6], d["state"][:8]), 0, 0)
        if d["reason"] != "NONE":
            oled.text("ERR:" + d["reason"][:11], 0, 10)
        else:
            oled.text(AP_IP, 0, 10)
        oled.text("RPM:{:>5.0f}".format(d["rpm"]), 0, 24)
        oled.text("TMP:{:>5.1f}C".format(d["temp"]), 0, 34)
        oled.text("VIB:{:>5.2f}g".format(d["vib"]), 0, 44)
        oled.text("{:.1f}V {:>3.0f}mA".format(d["volt"], d["curr"]), 0, 54)
        oled.show()
    except Exception as e:
        hw_errors["OLED_RD"] = str(e)


# -- Bidirectional Command Parser (UART + Web) -----------------------------
def handle_command(cmd_line):
    global IR_DEB_US, MACHINE_ID, MACHINE_NAME, MACHINE_ZONE
    line = cmd_line.strip()
    if not line:
        return "EMPTY"
    up = line.upper()
    if up == "START":
        ok = start_motor()
        return "OK:START" if ok else "BLOCKED:FAULT"
    if up == "STOP":
        stop_motor()
        return "OK:STOP"
    if up == "RESET":
        reset_fault()
        return "OK:RESET"
    if up == "TEST_ALERT":
        emit_manager_alert(
            "TEST_ALERT", "DEMO_CHECK",
            last_telem["rpm"], last_telem["temp"], last_telem["vib"],
            last_telem["volt"], last_telem["curr"], last_sd_file
        )
        return "OK:TEST_ALERT"
    if up.startswith("PWM:"):
        try:
            val = max(0, min(100, int(float(line[4:]))))
            CFG["pwm_pct"] = val
            if motor_running and sys_state != STATE_FAULT:
                set_motor(val)
            return "OK:PWM={}".format(val)
        except Exception:
            return "ERR:PWM"
    if up.startswith("LIM:"):
        mapping = {
            "temp": "temp_max", "vib": "vib_max", "curr": "curr_max",
            "volt": "volt_min", "rmin": "rpm_min", "rmax": "rpm_max",
            "toff": "temp_offset",
        }
        for pair in line[4:].split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                k = k.strip().lower()
                if k in mapping:
                    try:
                        CFG[mapping[k]] = float(v.strip())
                    except Exception:
                        pass
        return "OK:LIM"
    if up.startswith("IR:"):
        for pair in line[3:].split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                k = k.strip().lower()
                try:
                    fv = float(v.strip())
                    if k == "ppr" and fv >= 1.0:
                        CFG["ppr"] = fv
                    elif k == "deb" and 1.0 <= fv <= 100.0:
                        CFG["ir_deb_ms"] = fv
                        IR_DEB_US = int(fv * 1000)
                    elif k == "ema" and 0.05 <= fv <= 1.0:
                        CFG["ir_ema"] = fv
                except Exception:
                    pass
        return "OK:IR"
    if up.startswith("ID:"):
        for pair in line[3:].split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                k = k.strip().lower()
                v = v.strip()[:28]
                if k == "id" and v:
                    MACHINE_ID = v
                elif k == "name" and v:
                    MACHINE_NAME = v
                elif k == "zone" and v:
                    MACHINE_ZONE = v
        return "OK:ID"
    return "ERR:UNKNOWN"


# -- Compact Mobile-First Web SCADA (4 Small Chunks -> Low ESP32 Heap) ---
HTML_PARTS = (
    (
        b'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width='
        b'device-width,initial-scale=1,maximum-scale=1"><title>Omni-Guardian SCADA</title><style>*{box-siz'
        b'ing:border-box;-webkit-tap-highlight-color:transparent}:root{--bg:#060a14;--c:#0e1628;--b:#1d2b4'
        b'9;--t:#f1f5f9;--m:#94a3b8;--cy:#22d3ee;--or:#fb923c;--vi:#a78bfa;--gr:#34d399;--am:#f59e0b;--rd:'
        b'#f43f5e}body{margin:0;padding:10px;background:var(--bg);color:var(--t);font-family:system-ui,-ap'
        b'ple-system,Segoe UI,Roboto,sans-serif;overflow-x:hidden}.top{display:flex;justify-content:space-'
        b'between;align-items:center;gap:8px;margin-bottom:8px}.brand{font-weight:800;font-size:17px;lette'
        b'r-spacing:.04em}.sub{font-size:11px;color:var(--m)}.pill{display:inline-flex;align-items:center;'
        b'gap:6px;padding:4px 9px;border-radius:999px;background:var(--c);border:1px solid var(--b);font-s'
        b'ize:11px;font-weight:700;white-space:nowrap}.dot{width:8px;height:8px;border-radius:50%;backgrou'
        b'nd:var(--am)}.dot.ok{background:var(--gr)}.dot.bad{background:var(--rd)}.mbar{display:flex;flex-'
        b'wrap:wrap;justify-content:space-between;align-items:center;gap:6px;padding:7px 10px;border-radiu'
        b's:10px;background:#0b1324;border:1px solid var(--b);font-size:11px;margin-bottom:8px}.mtag{color'
        b':var(--cy);font-weight:800;font-family:ui-monospace,monospace}.toast{display:none;padding:11px 1'
        b'2px;border-radius:12px;background:#3b0a18;border:2px solid var(--rd);color:#ffe4e6;margin-bottom'
        b':9px}.toast.show{display:block}.thead{display:flex;justify-content:space-between;align-items:cen'
        b'ter;font-weight:800;font-size:13px;margin-bottom:4px}.tbody{font-size:12px;line-height:1.4;font-'
        b'family:ui-monospace,monospace}.banner{padding:10px 12px;border-radius:12px;background:var(--c);b'
        b'order:1px solid var(--b);margin-bottom:8px;display:flex;flex-wrap:wrap;justify-content:space-bet'
        b'ween;align-items:center;gap:6px}.banner.norm{border-color:#15803d;background:#0a2217}.banner.war'
        b'n{border-color:#b45309;background:#2a1c06}.banner.fault{border-color:#be123c;background:#2e0b16}'
        b'.bstate{font-size:15px;font-weight:800}.bmeta{font-size:11px;color:var(--m);font-family:ui-monos'
        b'pace,monospace}.kpis{display:grid;grid-template-columns:repeat(2,1fr);gap:7px;margin-bottom:8px}'
        b'@media(min-width:680px){.kpis{grid-template-columns:repeat(4,1fr)}}.kpi{background:var(--c);bord'
        b'er:1px solid var(--b);border-radius:11px;padding:8px 10px}.klbl{font-size:10px;color:var(--m);te'
        b'xt-transform:uppercase;letter-spacing:.05em}.kval{font-size:21px;font-weight:800;font-family:ui-'
        b'monospace,monospace;margin-top:2px}.ku{font-size:11px;color:var(--m);margin-left:3px}.ctrl{displ'
        b'ay:grid;grid-template-columns:repeat(3,1fr);gap:7px;margin-bottom:7px}.act{display:grid;grid-tem'
        b'plate-columns:1fr 1fr;gap:7px;margin-bottom:8px}button{padding:10px 6px;border-radius:10px;borde'
        b'r:1px solid var(--b);font-weight:700;font-size:12px;color:var(--t);background:#15213b;cursor:poi'
        b'nter}button:active{transform:scale(.97)}.bgo{background:#0f5132;border-color:#198754}.bstp{backg'
        b'round:#4c1d24;border-color:#b42336}.brst{background:#1e3a5f;border-color:#2c5282}.balrt{backgrou'
        b'nd:#1e293b;border-color:#38bdf8}.balrt.on{background:#0c4a6e;border-color:var(--cy)}.pwm{display'
        b':flex;align-items:center;gap:9px;background:var(--c);border:1px solid var(--b);border-radius:10p'
        b'x;padding:7px 10px;margin-bottom:8px;font-size:12px}.pwm input{flex:1;accent-color:var(--cy)}.ta'
        b'bs{display:flex;gap:5px;margin-bottom:8px;overflow-x:auto}.tab{flex:1;min-width:54px;padding:7px'
        b' 4px;font-size:11px;border-radius:8px;background:var(--c)}.tab.actv{background:#0369a1;border-co'
        b'lor:var(--cy)}.grid{display:grid;grid-template-columns:1fr;gap:9px}@media(min-width:720px){.grid'
        b'{grid-template-columns:repeat(2,1fr)}}.card{background:var(--c);border:1px solid var(--b);border'
        b'-radius:12px;padding:9px}.card.hide{display:none}.card.full{grid-column:1 / -1}.ch{display:flex;'
        b'justify-content:space-between;align-items:center;margin-bottom:5px;gap:6px}.ct{font-size:12px;fo'
        b'nt-weight:700;text-transform:uppercase}.cv{font-size:11px;font-family:ui-monospace,monospace;col'
        b'or:var(--m)}canvas{display:block;width:100%;height:165px;background:#080e1c;border-radius:8px;bo'
        b'rder:1px solid #16233b}.card.full canvas{height:230px}.sec{margin-top:10px;background:var(--c);b'
        b'order:1px solid var(--b);border-radius:12px;padding:10px}.sh{display:flex;justify-content:space-'
        b'between;align-items:center;font-size:12px;font-weight:800;letter-spacing:.04em;color:var(--cy);m'
        b'argin-bottom:6px}.alog{font-size:11px;font-family:ui-monospace,monospace;color:#e2e8f0;max-heigh'
        b't:150px;overflow-y:auto}.aitem{padding:6px 0;border-bottom:1px solid #16233b;line-height:1.35}.a'
        b'item:last-child{border-bottom:0}.ucgrid{display:grid;grid-template-columns:1fr;gap:7px;margin-to'
        b'p:6px}@media(min-width:680px){.ucgrid{grid-template-columns:repeat(2,1fr)}}.uc{background:#080e1'
        b'c;border:1px solid #16233b;border-radius:9px;padding:8px 9px}.uct{font-size:12px;font-weight:700'
        b';color:var(--t);margin-bottom:2px}.ucd{font-size:11px;color:var(--m);line-height:1.35}.err{displ'
        b'ay:none;margin-top:9px;padding:9px;border-radius:10px;background:#2e0b16;border:1px solid var(--'
        b'rd);color:#fecdd3;font-size:11px;font-family:ui-monospace,monospace;word-break:break-word}.err.s'
        b'how{display:block}</style></head><body>'
    ),
    (
        b'<div class="top"><div><div class="brand">OMNI-GUARDIAN</div><div class="sub">TEAM MACH-360 &bull'
        b'; EDGE SCADA</div></div><div class="pill"><span id="dot" class="dot"></span><span id="ltxt">CONN'
        b'ECTING</span></div></div><div class="mbar"><div><span id="mId" class="mtag">MTR-01</span> &bull;'
        b' <span id="mName">Industrial Motor #1</span> (<span id="mZone">Shop Floor - Bay A</span>)</div><'
        b'div id="nStat" style="color:var(--m)">Alerts: Local AP</div></div><div id="toast" class="toast">'
        b'<div class="thead"><span id="tHead">MANAGER FAULT ALERT</span><button style="padding:3px 8px;fon'
        b't-size:11px;background:#4c1d24" onclick="hideToast()">Dismiss</button></div><div id="tBody" clas'
        b's="tbody"></div></div><div id="ban" class="banner"><div id="bSt" class="bstate">WAITING FOR TELE'
        b'METRY...</div><div id="bMt" class="bmeta">Strikes 0/3 | SD: --</div></div><div class="kpis"><div'
        b' class="kpi"><div class="klbl">Speed</div><div class="kval" style="color:var(--cy)"><span id="kR'
        b'pm">--</span><span class="ku">RPM</span></div></div><div class="kpi"><div class="klbl">Die Temp<'
        b'/div><div class="kval" style="color:var(--or)"><span id="kTmp">--</span><span class="ku">&deg;C<'
        b'/span></div></div><div class="kpi"><div class="klbl">Vibration</div><div class="kval" style="col'
        b'or:var(--vi)"><span id="kVib">--</span><span class="ku">g</span></div></div><div class="kpi"><di'
        b'v class="klbl">Power</div><div class="kval" style="color:var(--gr)"><span id="kPwr">--</span><sp'
        b'an class="ku">W</span></div></div></div><div class="ctrl"><button class="bgo" onclick="cmd(\'STAR'
        b'T\')">START</button><button class="bstp" onclick="cmd(\'STOP\')">STOP</button><button class="brst" '
        b'onclick="cmd(\'RESET\')">RESET</button></div><div class="act"><button id="alBtn" class="balrt" onc'
        b'lick="toggleAudio()">Enable Phone Alerts</button><button onclick="cmd(\'TEST_ALERT\')">Test Manage'
        b'r Alert</button></div><div class="pwm"><span>PWM</span><input id="pRng" type="range" min="30" ma'
        b'x="100" value="85" oninput="document.getElementById(\'pLbl\').textContent=this.value+\'%\'" onchange'
        b'="cmd(\'PWM:\'+this.value)"><span id="pLbl" style="font-family:ui-monospace,monospace;min-width:34'
        b'px;text-align:right">85%</span></div><div class="tabs"><button class="tab actv" onclick="setView'
        b'(\'all\',this)">All 4</button><button class="tab" onclick="setView(\'rpm\',this)">RPM</button><butto'
        b'n class="tab" onclick="setView(\'tmp\',this)">Temp</button><button class="tab" onclick="setView(\'v'
        b'ib\',this)">Vib</button><button class="tab" onclick="setView(\'pwr\',this)">Power</button></div><di'
        b'v class="grid"><div id="gRpm" class="card"><div class="ch"><span class="ct" style="color:var(--c'
        b'y)">1. RPM Tachometer</span><span id="vRpm" class="cv">Safe 200-325</span></div><canvas id="cRpm'
        b'" width="320" height="165"></canvas></div><div id="gTmp" class="card"><div class="ch"><span clas'
        b's="ct" style="color:var(--or)">2. Die Temp (&deg;C)</span><span id="vTmp" class="cv">Lim 42.0</s'
        b'pan></div><canvas id="cTmp" width="320" height="165"></canvas></div><div id="gVib" class="card">'
        b'<div class="ch"><span class="ct" style="color:var(--vi)">3. Vibration (g)</span><span id="vVib" '
        b'class="cv">Lim 10.0</span></div><canvas id="cVib" width="320" height="165"></canvas></div><div i'
        b'd="gPwr" class="card"><div class="ch"><span class="ct" style="color:var(--gr)">4. Current (mA) &'
        b'amp; Voltage (V)</span><span id="vPwr" class="cv">--</span></div><canvas id="cPwr" width="320" h'
        b'eight="165"></canvas></div></div><div class="sec"><div class="sh"><span>MANAGER ALERT LOG</span>'
        b'<span id="aCnt" style="color:var(--m)">0 events</span></div><div id="aLog" class="alog">No machi'
        b'ne faults recorded yet.</div></div><div class="sec"><div class="sh"><span>REAL-LIFE INDUSTRIAL U'
        b'SE CASES</span><span style="color:var(--m)">Where Omni-Guardian Fits</span></div><div class="ucg'
        b'rid"><div class="uc"><div class="uct">Factory Conveyors &amp; CNC Spindles</div><div class="ucd"'
        b'>Catches bearing wear (vibration) and jammed belts (current/RPM drop) before motors burn out or '
        b'halt an assembly line.</div></div><div class="uc"><div class="uct">Water &amp; Coolant Pumps</di'
        b'v><div class="ucd">Detects dry-running, impeller blockage, and overheating early, cutting power '
        b'and alerting managers which pump tripped.</div></div><div class="uc"><div class="uct">HVAC Blowe'
        b'rs &amp; Cold Storage</div><div class="ucd">Protects 24/7 ventilation and refrigeration motors i'
        b'n hospitals, server rooms, and warehouses from unplanned shutdowns.</div></div><div class="uc"><'
        b'div class="uct">Agricultural Irrigation Pumps</div><div class="ucd">Guards rural borewell motors'
        b' against voltage brownouts and dry loads offline, with optional push alerts to the operator phon'
        b'e.</div></div><div class="uc"><div class="uct">Robotic Arms &amp; Packaging Lines</div><div clas'
        b's="ucd">Delivers edge-speed auto cutoff and 180s black-box CSV logs so engineers can trace root '
        b'causes without cloud dependency.</div></div></div></div><div id="eBox" class="err"><div style="d'
        b'isplay:flex;justify-content:space-between;align-items:center;margin-bottom:4px;font-weight:700">'
        b'<span>DIAGNOSTICS</span><button style="padding:2px 7px;font-size:11px;background:#4c1d24" onclic'
        b'k="clrErr()">Clear</button></div><div id="eList"></div></div>'
    ),
    (
        b'<script>var MAXP=60,view="all",audioOn=false,actx=null,seenSeq=0,ptmr=null;var H={rpm:[],tmp:[],'
        b'vib:[],curr:[],volt:[]};var L={temp:42,vib:10,curr:320,volt:4.5,rmin:200,rmax:325};var E=[];func'
        b'tion esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;");}function logE(m){if(!m)'
        b'return;if(E.indexOf(m)===-1){E.unshift(m);if(E.length>6)E.pop();}var b=document.getElementById("'
        b'eBox"),l=document.getElementById("eList");if(!b||!l)return;b.className=E.length?"err show":"err"'
        b';l.innerHTML=E.map(function(x){return"<div>&bull; "+esc(x)+"</div>";}).join("");}function clrErr'
        b'(){E=[];document.getElementById("eBox").className="err";}window.onerror=function(m,u,ln){logE("J'
        b'S: "+m+" (L"+ln+")");};function xhrJson(url,ms,cb){try{var x=new XMLHttpRequest();x.open("GET",u'
        b'rl+(url.indexOf("?")>-1?"&":"?")+"_="+Date.now(),true);x.timeout=ms;x.onreadystatechange=functio'
        b'n(){if(x.readyState!==4)return;if(x.status>=200&&x.status<300){try{cb(null,JSON.parse(x.response'
        b'Text));}catch(e){cb(new Error("Bad JSON "+url),null);}}else{cb(new Error("HTTP "+x.status+" "+ur'
        b'l),null);}};x.ontimeout=function(){cb(new Error("Timeout "+url),null);};x.onerror=function(){cb('
        b'new Error("Net err "+url),null);};x.send();}catch(e){cb(e,null);}}function toggleAudio(){audioOn'
        b'=!audioOn;var b=document.getElementById("alBtn");if(audioOn){try{var AC=window.AudioContext||win'
        b'dow.webkitAudioContext;if(AC&&!actx)actx=new AC();if(actx&&actx.state==="suspended")actx.resume('
        b');beep(880,120);}catch(_){}if(window.Notification&&Notification.permission==="default"){try{Noti'
        b'fication.requestPermission();}catch(_){}}b.className="balrt on";b.textContent="Phone Alerts: ON"'
        b';}else{b.className="balrt";b.textContent="Enable Phone Alerts";}}function beep(f,ms){if(!audioOn'
        b'||!actx)return;try{var o=actx.createOscillator(),g=actx.createGain();o.type="square";o.frequency'
        b'.value=f;g.gain.value=0.14;o.connect(g);g.connect(actx.destination);o.start();setTimeout(functio'
        b'n(){try{o.stop();}catch(_){}},ms);}catch(_){}}function triggerPhoneAlert(al){document.getElement'
        b'ById("tHead").textContent=al.level+" ON "+al.machine_id+" ("+al.machine_name+")";document.getEle'
        b'mentById("tBody").textContent=al.msg;document.getElementById("toast").className="toast show";if('
        b'audioOn){beep(1100,180);setTimeout(function(){beep(850,240);},240);try{if(navigator.vibrate)navi'
        b'gator.vibrate([260,120,260,120,380]);}catch(_){}}if(window.Notification&&Notification.permission'
        b'==="granted"){try{new Notification("Omni-Guardian "+al.level+": "+al.machine_id,{body:al.msg});}'
        b'catch(_){}}}function hideToast(){document.getElementById("toast").className="toast";}function re'
        b'nderAlerts(list){var box=document.getElementById("aLog"),cnt=document.getElementById("aCnt");if('
        b'!list||!list.length){cnt.textContent="0 events";box.textContent="No machine faults recorded yet.'
        b'";return;}cnt.textContent=list.length+" event"+(list.length===1?"":"s");box.innerHTML=list.map(f'
        b'unction(a){var col=a.level==="FAULT"?"#fda4af":"#7dd3fc";return"<div class=\\"aitem\\"><b style=\\"'
        b'color:"+col+"\\">["+esc(a.machine_id)+"] "+esc(a.level)+" - "+esc(a.reason)+"</b> (t="+a.t+"s)<br'
        b'>"+esc(a.msg)+"</div>";}).join("");}function loadAlerts(){xhrJson("/api/alerts",2500,function(e,'
        b'res){if(!e&&res&&res.alerts)renderAlerts(res.alerts);});}function setView(v,btn){view=v;var tbs='
        b'document.querySelectorAll(".tab");for(var i=0;i<tbs.length;i++)tbs[i].classList.remove("actv");i'
        b'f(btn)btn.classList.add("actv");var map={rpm:"gRpm",tmp:"gTmp",vib:"gVib",pwr:"gPwr"};for(var k '
        b'in map){var el=document.getElementById(map[k]);if(!el)continue;el.className=(v==="all")?"card":('
        b'v===k)?"card full":"card hide";}setTimeout(drawAll,30);}function cmd(c){xhrJson("/api/cmd?c="+en'
        b'codeURIComponent(c),2500,function(e,r){if(e){logE("CMD: "+e.message);return;}if(r&&r.reply&&r.re'
        b'ply.indexOf("BLOCKED")===0)logE("Motor locked in FAULT - press RESET first");poll(true);if(c==="'
        b'TEST_ALERT")loadAlerts();});}'
    ),
    (
        b'function drawOne(id,arr,o){var c=document.getElementById(id);if(!c||c.offsetParent===null)return'
        b';var r=c.getBoundingClientRect();var w=Math.max(240,Math.floor(c.clientWidth||r.width||300));var'
        b' h=Math.max(145,Math.floor(c.clientHeight||r.height||165));var dpr=Math.min(window.devicePixelRa'
        b'tio||1,2),bw=Math.round(w*dpr),bh=Math.round(h*dpr);if(c.width!==bw||c.height!==bh){c.width=bw;c'
        b'.height=bh;}var ctx=c.getContext("2d");ctx.setTransform(dpr,0,0,dpr,0,0);ctx.fillStyle="#080e1c"'
        b';ctx.fillRect(0,0,w,h);var pL=38,pR=o.d2?36:10,pT=14,pB=17,pw=w-pL-pR,ph=h-pT-pB,mn=o.mn,mx=o.mx'
        b',i;for(i=0;i<arr.length;i++){if(arr[i]<mn)mn=arr[i];if(arr[i]>mx)mx=arr[i];}if(o.band){if(o.band'
        b'[0]<mn)mn=o.band[0];if(o.band[1]>mx)mx=o.band[1];}if(o.lim!==undefined&&o.lim>mx)mx=o.lim;var sp'
        b'=Math.max(mx-mn,0.1);mn-=sp*0.08;mx+=sp*0.12;if(o.z&&mn<0)mn=0;sp=mx-mn;function yOf(v){return p'
        b'T+ph-((v-mn)/sp)*ph;}function xOf(k,n){return n<=1?(pL+pw*0.5):(pL+(k/(n-1))*pw);}if(o.band){var'
        b' y1=yOf(o.band[1]),y2=yOf(o.band[0]);ctx.fillStyle="rgba(34,211,238,0.09)";ctx.fillRect(pL,y1,pw'
        b',Math.max(1,y2-y1));}ctx.strokeStyle="#18243d";ctx.lineWidth=1;ctx.font="10px monospace";ctx.fil'
        b'lStyle="#94a3b8";ctx.textAlign="right";ctx.textBaseline="middle";for(i=0;i<=3;i++){var gy=pT+(i/'
        b'3)*ph,gv=mx-(i/3)*sp;ctx.beginPath();ctx.moveTo(pL,gy);ctx.lineTo(w-pR,gy);ctx.stroke();ctx.fill'
        b'Text(gv.toFixed(o.dec||0),pL-4,gy);}if(o.lim!==undefined){var ly=yOf(o.lim);ctx.save();if(ctx.se'
        b'tLineDash)ctx.setLineDash([4,4]);ctx.strokeStyle="#f43f5e";ctx.lineWidth=1.2;ctx.beginPath();ctx'
        b'.moveTo(pL,ly);ctx.lineTo(w-pR,ly);ctx.stroke();ctx.restore();ctx.fillStyle="#fda4af";ctx.textAl'
        b'ign="left";ctx.fillText("LIM "+Number(o.lim).toFixed(o.dec||0),pL+4,Math.max(pT+6,ly-7));}if(o.d'
        b'2){var m2=8.0;for(i=0;i<o.d2.length;i++)if(o.d2[i]>m2)m2=o.d2[i]*1.15;ctx.fillStyle="#22d3ee";ct'
        b'x.textAlign="left";for(i=0;i<=3;i++)ctx.fillText((m2-(i/3)*m2).toFixed(1)+"V",w-pR+3,pT+(i/3)*ph'
        b');if(o.d2.length){ctx.strokeStyle="#22d3ee";ctx.lineWidth=1.7;ctx.beginPath();for(i=0;i<o.d2.len'
        b'gth;i++){var vx=xOf(i,o.d2.length),vy=pT+ph-(o.d2[i]/m2)*ph;if(i===0)ctx.moveTo(vx,vy);else ctx.'
        b'lineTo(vx,vy);}if(o.d2.length>1)ctx.stroke();ctx.fillStyle="#22d3ee";ctx.beginPath();ctx.arc(xOf'
        b'(o.d2.length-1,o.d2.length),pT+ph-(o.d2[o.d2.length-1]/m2)*ph,2.8,0,6.283);ctx.fill();}}if(!arr.'
        b'length){ctx.fillStyle="#64748b";ctx.textAlign="center";ctx.fillText("Waiting for live data...",p'
        b'L+pw/2,pT+ph/2);}else if(arr.length===1){var sx=xOf(0,1),sy=yOf(arr[0]);ctx.fillStyle=o.col;ctx.'
        b'beginPath();ctx.arc(sx,sy,4,0,6.283);ctx.fill();ctx.textAlign="center";ctx.fillText(arr[0].toFix'
        b'ed(o.dec||0),sx,Math.max(pT+8,sy-10));}else{ctx.beginPath();for(i=0;i<arr.length;i++){var px=xOf'
        b'(i,arr.length),py=yOf(arr[i]);if(i===0)ctx.moveTo(px,py);else ctx.lineTo(px,py);}ctx.strokeStyle'
        b'=o.col;ctx.lineWidth=2;ctx.stroke();ctx.lineTo(xOf(arr.length-1,arr.length),pT+ph);ctx.lineTo(xO'
        b'f(0,arr.length),pT+ph);ctx.closePath();ctx.fillStyle=o.fl;ctx.fill();ctx.fillStyle=o.col;ctx.beg'
        b'inPath();ctx.arc(xOf(arr.length-1,arr.length),yOf(arr[arr.length-1]),3,0,6.283);ctx.fill();}ctx.'
        b'fillStyle="#64748b";ctx.textAlign="left";ctx.fillText("-"+Math.max(0,arr.length-1)+"s",pL,h-6);c'
        b'tx.textAlign="right";ctx.fillText("Now",w-pR,h-6);}function drawAll(){var jobs=[["cRpm",H.rpm,{m'
        b'n:0,mx:380,z:1,dec:0,col:"#22d3ee",fl:"rgba(34,211,238,0.14)",band:[L.rmin,L.rmax],lim:L.rmax}],'
        b'["cTmp",H.tmp,{mn:18,mx:48,z:0,dec:1,col:"#fb923c",fl:"rgba(251,146,60,0.14)",lim:L.temp}],["cVi'
        b'b",H.vib,{mn:0,mx:12,z:1,dec:2,col:"#a78bfa",fl:"rgba(167,139,250,0.14)",lim:L.vib}],["cPwr",H.c'
        b'urr,{mn:0,mx:400,z:1,dec:0,col:"#34d399",fl:"rgba(52,211,153,0.12)",lim:L.curr,d2:H.volt}]];for('
        b'var i=0;i<jobs.length;i++){try{drawOne(jobs[i][0],jobs[i][1],jobs[i][2]);}catch(e){logE("Chart "'
        b'+jobs[i][0]+": "+e.message);}}}function push(a,v){a.push(Number(v)||0);if(a.length>MAXP)a.shift('
        b');}function apply(d){if(d.lim)L=d.lim;if(d.machine_id)document.getElementById("mId").textContent'
        b'=d.machine_id;if(d.machine_name)document.getElementById("mName").textContent=d.machine_name;if(d'
        b'.zone)document.getElementById("mZone").textContent=d.zone;if(d.notify_status)document.getElement'
        b'ById("nStat").textContent="Alerts: "+d.notify_status;document.getElementById("kRpm").textContent'
        b'=Number(d.rpm).toFixed(0);document.getElementById("kTmp").textContent=Number(d.temp).toFixed(1);'
        b'document.getElementById("kVib").textContent=Number(d.vib).toFixed(2);document.getElementById("kP'
        b'wr").textContent=Number(d.pwr).toFixed(2);document.getElementById("vRpm").textContent="Safe "+L.'
        b'rmin.toFixed(0)+"-"+L.rmax.toFixed(0);document.getElementById("vTmp").textContent="Lim "+L.temp.'
        b'toFixed(1)+" C";document.getElementById("vVib").textContent="Lim "+L.vib.toFixed(1)+" g";documen'
        b't.getElementById("vPwr").textContent=Number(d.curr).toFixed(0)+"mA / "+Number(d.volt).toFixed(2)'
        b'+"V";var rng=document.getElementById("pRng");if(rng&&document.activeElement!==rng&&d.pwm_cfg!==u'
        b'ndefined){rng.value=d.pwm_cfg;document.getElementById("pLbl").textContent=d.pwm_cfg+"%";}var st='
        b'd.state||"UNKNOWN",rs=(d.reason&&d.reason!=="NONE")?d.reason:"";document.getElementById("ban").c'
        b'lassName="banner"+(st==="FAULT"?" fault":st.indexOf("WARN")===0?" warn":st==="NORMAL"?" norm":""'
        b');document.getElementById("bSt").textContent=rs?(st+" - "+rs):st;var sdT=d.sd?(d.sd_file?("Saved'
        b' "+d.sd_file):"OK"):"NO CARD";document.getElementById("bMt").textContent="Strikes "+(d.strikes||'
        b'0)+"/3 | PWM "+(d.pwm||0)+"% | SD: "+sdT;if(d.errs&&d.errs.length)for(var i=0;i<d.errs.length;i+'
        b'+)logE("HW: "+d.errs[i]);if(d.alert_seq&&d.alert_seq>seenSeq){seenSeq=d.alert_seq;if(d.last_aler'
        b't)triggerPhoneAlert(d.last_alert);loadAlerts();}push(H.rpm,d.rpm);push(H.tmp,d.temp);push(H.vib,'
        b'd.vib);push(H.curr,d.curr);push(H.volt,d.volt);drawAll();}function poll(once){if(!once&&ptmr)cle'
        b'arTimeout(ptmr);xhrJson("/api/data",2500,function(e,d){var dt=document.getElementById("dot"),lt='
        b'document.getElementById("ltxt");if(e){dt.className="dot bad";lt.textContent="RETRYING";logE(e.me'
        b'ssage);}else if(d){dt.className="dot ok";lt.textContent="LIVE";apply(d);}if(!once)ptmr=setTimeou'
        b't(function(){poll(false);},1000);});}function boot(){drawAll();xhrJson("/api/hist",3000,function'
        b'(e,h){if(!e&&h&&h.rpm){H.rpm=h.rpm.slice(-MAXP);H.tmp=h.tmp.slice(-MAXP);H.vib=h.vib.slice(-MAXP'
        b');H.curr=h.curr.slice(-MAXP);H.volt=h.volt.slice(-MAXP);if(h.lim)L=h.lim;if(h.alert_seq)seenSeq='
        b'h.alert_seq;drawAll();}loadAlerts();poll(false);});}window.addEventListener("resize",drawAll);wi'
        b'ndow.addEventListener("orientationchange",function(){setTimeout(drawAll,120);});if(document.read'
        b'yState==="loading")document.addEventListener("DOMContentLoaded",boot);else boot();</script></bod'
        b'y></html>'
    ),
)
HTML_TOTAL_LEN = sum(len(p) for p in HTML_PARTS)


# -- Bulletproof POLLOUT-Aware Chunked HTTP Delivery -----------------------
def _send_all(cl, data):
    mv = memoryview(data)
    total = len(mv)
    sent = 0
    retries = 0
    wp = select.poll()
    wp.register(cl, select.POLLOUT)
    try:
        while sent < total:
            ready = wp.poll(250)
            if not ready:
                retries += 1
                if retries > 25:
                    return False
                continue
            end = sent + 512
            if end > total:
                end = total
            try:
                n = cl.send(mv[sent:end])
            except OSError:
                retries += 1
                if retries > 30:
                    return False
                time.sleep_ms(10)
                continue
            if not n:
                retries += 1
                if retries > 30:
                    return False
                time.sleep_ms(10)
                continue
            retries = 0
            sent += n
        return True
    finally:
        try:
            wp.unregister(cl)
        except Exception:
            pass


def _send_resp(cl, status, ctype, body):
    is_parts = isinstance(body, tuple)
    blen = HTML_TOTAL_LEN if is_parts else len(body)
    hdr = (
        "HTTP/1.1 {}\r\n"
        "Content-Type: {}\r\n"
        "Content-Length: {}\r\n"
        "Cache-Control: no-store\r\n"
        "Access-Control-Allow-Origin: *\r\n"
        "Connection: close\r\n\r\n"
    ).format(status, ctype, blen).encode("utf-8")
    if not _send_all(cl, hdr):
        return
    if is_parts:
        for part in body:
            if not _send_all(cl, part):
                return
    elif body:
        _send_all(cl, body)


def _limits_dict():
    return {
        "temp": CFG["temp_max"],
        "vib": CFG["vib_max"],
        "curr": CFG["curr_max"],
        "volt": CFG["volt_min"],
        "rmin": CFG["rpm_min"],
        "rmax": CFG["rpm_max"],
    }


def _url_decode(val):
    return (
        val.replace("+", " ")
        .replace("%3A", ":")
        .replace("%3a", ":")
        .replace("%2C", ",")
        .replace("%2c", ",")
        .replace("%3D", "=")
        .replace("%3d", "=")
        .replace("%20", " ")
    )


def handle_http(srv):
    cl = None
    try:
        cl, _addr = srv.accept()
        cl.settimeout(3.0)
        req = cl.recv(512)
        if not req:
            return
        first_line = req.split(b"\r\n", 1)[0].decode("utf-8", "ignore")
        parts = first_line.split(" ")
        target = parts[1] if len(parts) >= 2 else "/"
        if "?" in target:
            path, qs = target.split("?", 1)
        else:
            path, qs = target, ""

        if path == "/" or path == "/index.html":
            _send_resp(cl, "200 OK", "text/html; charset=utf-8", HTML_PARTS)
        elif path == "/favicon.ico":
            _send_resp(cl, "204 No Content", "text/plain", b"")
        elif path == "/api/data":
            payload = dict(last_telem)
            payload["lim"] = _limits_dict()
            payload["pwm_cfg"] = CFG["pwm_pct"]
            payload["last_alert"] = last_alert
            _send_resp(cl, "200 OK", "application/json", json.dumps(payload).encode("utf-8"))
        elif path == "/api/hist":
            h_obj = {
                "rpm": [round(x[1], 1) for x in web_hist],
                "tmp": [round(x[2], 1) for x in web_hist],
                "vib": [round(x[3], 2) for x in web_hist],
                "curr": [round(x[4], 1) for x in web_hist],
                "volt": [round(x[5], 2) for x in web_hist],
                "lim": _limits_dict(),
                "alert_seq": alert_seq,
            }
            _send_resp(cl, "200 OK", "application/json", json.dumps(h_obj).encode("utf-8"))
        elif path == "/api/alerts":
            _send_resp(
                cl, "200 OK", "application/json",
                json.dumps({"alerts": alerts_log, "alert_seq": alert_seq}).encode("utf-8")
            )
        elif path == "/api/cmd":
            cmd_val = ""
            for pair in qs.split("&"):
                if pair.startswith("c="):
                    cmd_val = _url_decode(pair[2:])
            reply = handle_command(cmd_val)
            _send_resp(cl, "200 OK", "application/json", json.dumps({"reply": reply}).encode("utf-8"))
        else:
            _send_resp(cl, "404 Not Found", "text/plain", b"Not Found")
    except Exception:
        pass
    finally:
        if cl is not None:
            try:
                cl.close()
            except Exception:
                pass


# -- Start Offline AP + Optional Internet STA Wi-Fi ------------------------
ap = network.WLAN(network.AP_IF)
ap.active(True)
try:
    ap.config(ssid=AP_SSID, password=AP_PASS, authmode=network.AUTH_WPA_WPA2_PSK)
except Exception:
    ap.config(essid=AP_SSID, password=AP_PASS)
try:
    ap.ifconfig((AP_IP, "255.255.255.0", AP_IP, AP_IP))
except Exception as e:
    hw_errors["WIFI"] = str(e)

if STA_SSID:
    try:
        sta_if = network.WLAN(network.STA_IF)
        sta_if.active(True)
        sta_if.connect(STA_SSID, STA_PASS)
        t0 = time.ticks_ms()
        while not sta_if.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < 6000:
            time.sleep_ms(200)
        if sta_if.isconnected():
            notify_status = "PUSH + LOCAL AP READY"
        else:
            notify_status = "LOCAL AP READY (STA OFFLINE)"
    except Exception as e:
        hw_errors["STA"] = str(e)
        notify_status = "LOCAL AP READY"

http_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
http_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
http_srv.bind(("0.0.0.0", 80))
http_srv.listen(4)
http_srv.setblocking(False)

poller = select.poll()
poller.register(sys.stdin, select.POLLIN)
poller.register(http_srv, select.POLLIN)

set_motor(0)
set_rgb(0, 0, 1)

# -- Main Non-Blocking Edge Telemetry Loop ---------------------------------
last_mpu_ms = time.ticks_ms()
last_eval_ms = time.ticks_ms()
uart_buf = ""

while True:
    now_ms = time.ticks_ms()

    try:
        events = poller.poll(10)
        for obj, ev in events:
            if not (ev & select.POLLIN):
                continue
            if obj is http_srv:
                handle_http(http_srv)
            elif obj is sys.stdin:
                ch = sys.stdin.read(1)
                if ch:
                    if ch in ("\n", "\r"):
                        if uart_buf:
                            handle_command(uart_buf)
                            uart_buf = ""
                    else:
                        uart_buf += ch
                        if len(uart_buf) > 160:
                            uart_buf = ""
    except Exception:
        pass

    if time.ticks_diff(now_ms, last_mpu_ms) >= 40:
        last_mpu_ms = now_ms
        poll_mpu_burst()

    update_indicators(now_ms)

    if time.ticks_diff(now_ms, last_eval_ms) >= 1000:
        last_eval_ms = now_ms
        up_s = time.ticks_diff(now_ms, boot_ms) // 1000

        rpm = calc_rpm()
        if vib_min_g is not None and vib_max_g is not None:
            vib_g = vib_max_g - vib_min_g
        else:
            vib_g = 0.0
        temp_c = (temp_acc / temp_cnt) if temp_cnt > 0 else 0.0
        vib_min_g = None
        vib_max_g = None
        temp_acc = 0.0
        temp_cnt = 0

        volt_v, curr_ma = read_ina()
        pwr_w = (volt_v * curr_ma) / 1000.0

        evaluate_faults(rpm, temp_c, vib_g, volt_v, curr_ma, now_ms)

        err_list = ["{}: {}".format(k, v) for k, v in hw_errors.items()]
        last_telem = {
            "t": up_s,
            "state": sys_state,
            "reason": fault_reason,
            "strikes": strikes,
            "rpm": round(rpm, 1),
            "temp": round(temp_c, 1),
            "vib": round(vib_g, 2),
            "volt": round(volt_v, 2),
            "curr": round(curr_ma, 1),
            "pwr": round(pwr_w, 2),
            "pwm": current_pwm,
            "sd": sd_ok,
            "sd_file": last_sd_file,
            "ip": AP_IP,
            "errs": err_list,
            "machine_id": MACHINE_ID,
            "machine_name": MACHINE_NAME,
            "zone": MACHINE_ZONE,
            "alert_seq": alert_seq,
            "notify_status": notify_status,
        }

        blackbox.append((
            up_s, rpm, temp_c, vib_g, volt_v, curr_ma, pwr_w,
            current_pwm, sys_state, fault_reason
        ))
        if len(blackbox) > MAX_BLACKBOX_ROWS:
            blackbox.pop(0)

        web_hist.append((up_s, rpm, temp_c, vib_g, curr_ma, volt_v))
        if len(web_hist) > MAX_WEB_HIST:
            web_hist.pop(0)

        update_oled(last_telem)
        print(json.dumps(last_telem))
        gc.collect()
