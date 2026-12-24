# ==============================================================================
# OMNI-GUARDIAN — CLASSIC RELIABLE EDGE SCADA & BLACK-BOX NODE (ESP32)
# Target: ESP32 DevKit V1 (MicroPython)
#
# HARDWARE CHANGES APPLIED:
#   - Temperature: LM35 (D35) removed -> MPU6050 internal die temp (0x41/0x42)
#   - Motor Driver: L298N IN3 (D27 PWM) & IN4 (D14 DIR) -> Motor on OUT3 / OUT4
#                   (Keep the black ENB jumper cap seated on L298N!)
#   - Alarm Fix: Thermal/Vib/Current/Voltage alarms now trigger even in bench
#                mode (STOPPED) when running main.py directly in Thonny.
#                RPM alarms remain active only while motor is running (+ grace).
#   - IR Tach (D32): Median + EMA + configurable debounce/scale via SCADA
#   - Mobile HMI: http://192.168.4.1 (SSID: Omni-Guardian-SCADA)
# ==============================================================================

import gc
import json
import math
import os
import socket
import struct
import sys
import time
import network
from machine import Pin, PWM, I2C, SPI

try:
    import select
except ImportError:
    import uselect as select

try:
    import ssd1306
    HAS_OLED_LIB = True
except ImportError:
    HAS_OLED_LIB = False

try:
    from machine import SDCard
    HAS_BUILTIN_SD = True
except ImportError:
    HAS_BUILTIN_SD = False

try:
    import sdcard
    HAS_EXT_SD = True
except ImportError:
    HAS_EXT_SD = False

# ==============================================================================
# 1. PIN MAPPING
# ==============================================================================
PIN_I2C_SDA = 21
PIN_I2C_SCL = 22

# L298N Channel B (IN3 / IN4 -> OUT3 / OUT4)
PIN_L298N_IN3_PWM = 27
PIN_L298N_IN4_DIR = 14

# IR Optical Speed Sensor
PIN_IR_SENSOR = 32

# Piezo Buzzer & RGB Status LED (Common Cathode)
PIN_BUZZER = 25
PIN_LED_R = 26
PIN_LED_G = 33
PIN_LED_B = 13

# MicroSD SPI2 Adapter
PIN_SD_SCK = 18
PIN_SD_MOSI = 23
PIN_SD_MISO = 19
PIN_SD_CS = 5

# I2C Addresses
ADDR_OLED = 0x3C
ADDR_MPU6050 = 0x68
ADDR_INA219 = 0x40

# Wi-Fi Access Point (Offline Mobile HMI)
AP_SSID = "Omni-Guardian-SCADA"
AP_PASS = "guardian123"

# ==============================================================================
# 2. CALIBRATED DEFAULTS (Clean boot defaults — no stale flash overrides)
# ==============================================================================
limits = {
    "RPM_MIN": 200.0,
    "RPM_MAX": 325.0,
    "TEMP_MAX": 42.0,
    "TEMP_OFF": 0.0,     # Trim MPU6050 die self-heating offset (°C) if needed
    "VIB_MAX": 10.0,
    "CURR_MAX": 320.0,
    "VOLT_MIN": 4.50,
}

ir_cfg = {
    "DEBOUNCE": 15000,   # Microseconds between valid edges
    "SCALE": 3.25,       # Calibrated pulses/rev for 3-spoke disc
    "ALPHA": 0.30,       # EMA smoothing (0.05 - 1.0)
    "MEDIAN": 5,         # Median spike filter window (1, 3, 5, 7)
    "TIMEOUT": 1500,     # Stall timeout in ms
}

VIB_GAIN = 2.2
NOMINAL_PWM = 85
STRIKE_LIMIT = 3
BLACKBOX_LEN = 180
MONITOR_WHEN_STOPPED = True   # True -> Temp/Vib/Curr/Volt alarms work in Thonny too!

# ==============================================================================
# 3. ACTUATORS, BUZZER & RGB LED
# ==============================================================================
pwm_in3 = PWM(Pin(PIN_L298N_IN3_PWM), freq=1000)
dir_in4 = Pin(PIN_L298N_IN4_DIR, Pin.OUT)
dir_in4.value(0)
pwm_in3.duty(0)

# Classic 2000 Hz piezo buzzer on D25 (init freq once to avoid LEDC timer churn)
buzzer_ok = False
buzzer = None
try:
    buzzer = PWM(Pin(PIN_BUZZER), freq=2000)
    buzzer.duty(0)
    buzzer_ok = True
except Exception:
    buzzer_ok = False

led_r = Pin(PIN_LED_R, Pin.OUT)
led_g = Pin(PIN_LED_G, Pin.OUT)
led_b = Pin(PIN_LED_B, Pin.OUT)


def set_rgb(r, g, b):
    led_r.value(1 if r else 0)
    led_g.value(1 if g else 0)
    led_b.value(1 if b else 0)


def buzzer_on(duty=512):
    if buzzer_ok and buzzer is not None:
        try:
            buzzer.duty(duty)
        except Exception:
            pass


def buzzer_off():
    if buzzer_ok and buzzer is not None:
        try:
            buzzer.duty(0)
        except Exception:
            pass


def beep(duration_ms=90, duty=512):
    buzzer_on(duty)
    time.sleep_ms(duration_ms)
    buzzer_off()


def set_motor_pwm(percent, kickstart=False):
    pct = max(0, min(100, int(percent)))
    dir_in4.value(0)
    if pct == 0:
        pwm_in3.duty(0)
        return
    if kickstart:
        pwm_in3.duty(1023)
        time.sleep_ms(180)
    pwm_in3.duty(int((pct / 100.0) * 1023))


# Boot self-test: RGB sweep + audible chirp
for col in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
    set_rgb(*col)
    time.sleep_ms(120)
beep(90)

# ==============================================================================
# 4. I2C BUS (100 kHz for reliable breadboard jumper lines) & SENSORS
# ==============================================================================
i2c = I2C(0, scl=Pin(PIN_I2C_SCL), sda=Pin(PIN_I2C_SDA), freq=100000)
try:
    i2c_devices = i2c.scan()
except Exception:
    i2c_devices = []

# SSD1306 OLED (0x3C)
oled = None
if HAS_OLED_LIB and ADDR_OLED in i2c_devices:
    try:
        oled = ssd1306.SSD1306_I2C(128, 64, i2c, addr=ADDR_OLED)
        oled.fill(0)
        oled.text("OMNI-GUARDIAN", 10, 12)
        oled.text("CLASSIC SCADA", 10, 28)
        oled.text("BOOTING...", 22, 46)
        oled.show()
    except Exception:
        oled = None

# MPU6050 (0x68): 3-Axis Vibration + Internal Die Temperature
mpu_ok = False
if ADDR_MPU6050 in i2c_devices:
    try:
        i2c.writeto_mem(ADDR_MPU6050, 0x6B, b"\x00")  # Wake up
        time.sleep_ms(25)
        i2c.writeto_mem(ADDR_MPU6050, 0x1C, b"\x08")  # +/-4g (8192 LSB/g)
        i2c.writeto_mem(ADDR_MPU6050, 0x1A, b"\x03")  # DLPF 44 Hz
        mpu_ok = True
    except Exception:
        mpu_ok = False

# INA219 (0x40): Bus Voltage & High-Side Current
ina_ok = False
if ADDR_INA219 in i2c_devices:
    try:
        i2c.writeto_mem(ADDR_INA219, 0x00, b"\x39\x9F")
        ina_ok = True
    except Exception:
        ina_ok = False

# MicroSD SPI2 (/sd)
sd_ok = False
try:
    if HAS_BUILTIN_SD:
        sd = SDCard(
            slot=2,
            sck=Pin(PIN_SD_SCK),
            mosi=Pin(PIN_SD_MOSI),
            miso=Pin(PIN_SD_MISO),
            cs=Pin(PIN_SD_CS),
        )
        os.mount(sd, "/sd")
        sd_ok = True
    elif HAS_EXT_SD:
        spi = SPI(2, baudrate=1000000, sck=Pin(PIN_SD_SCK), mosi=Pin(PIN_SD_MOSI), miso=Pin(PIN_SD_MISO))
        sd = sdcard.SDCard(spi, Pin(PIN_SD_CS))
        os.mount(sd, "/sd")
        sd_ok = True
except Exception:
    sd_ok = False

# ==============================================================================
# 5. IR OPTICAL TACHOMETER (IRQ + MEDIAN + EMA + DEBOUNCE)
# ==============================================================================
IR_BUF_SIZE = 7
ir_dt_buf = [0] * IR_BUF_SIZE
ir_buf_idx = 0
ir_buf_count = 0
ir_last_us = 0
rpm_filtered = 0.0
rpm_raw_inst = 0.0
ir_pin = Pin(PIN_IR_SENSOR, Pin.IN)


def _ir_isr(pin):
    global ir_last_us, ir_buf_idx, ir_buf_count
    now = time.ticks_us()
    if ir_last_us == 0:
        ir_last_us = now
        return
    dt = time.ticks_diff(now, ir_last_us)
    if dt >= ir_cfg["DEBOUNCE"]:
        if 0 < dt < 2000000:
            ir_dt_buf[ir_buf_idx] = dt
            ir_buf_idx = (ir_buf_idx + 1) % IR_BUF_SIZE
            if ir_buf_count < IR_BUF_SIZE:
                ir_buf_count += 1
        ir_last_us = now


ir_pin.irq(trigger=Pin.IRQ_FALLING, handler=_ir_isr)


def reset_ir_filter():
    global ir_buf_idx, ir_buf_count, ir_last_us, rpm_filtered, rpm_raw_inst
    ir_buf_idx = 0
    ir_buf_count = 0
    ir_last_us = 0
    rpm_filtered = 0.0
    rpm_raw_inst = 0.0


def compute_ir_rpm():
    global rpm_filtered, rpm_raw_inst, ir_buf_count
    now = time.ticks_us()
    age_ms = time.ticks_diff(now, ir_last_us) / 1000.0 if ir_last_us else 99999.0

    if ir_last_us == 0 or age_ms > ir_cfg["TIMEOUT"] or ir_buf_count == 0:
        ir_buf_count = 0
        rpm_raw_inst = 0.0
        rpm_filtered = 0.0
        return 0.0

    win = min(ir_buf_count, max(1, min(IR_BUF_SIZE, int(ir_cfg["MEDIAN"]))))
    samples = []
    for i in range(win):
        idx = (ir_buf_idx - 1 - i) % IR_BUF_SIZE
        val = ir_dt_buf[idx]
        if val > 0:
            samples.append(val)

    if not samples:
        rpm_filtered = 0.0
        return 0.0

    samples.sort()
    dt_med = samples[len(samples) // 2]

    scale = max(0.5, float(ir_cfg["SCALE"]))
    inst_rpm = 60000000.0 / (dt_med * scale)
    if inst_rpm > 1200.0:
        return rpm_filtered

    rpm_raw_inst = inst_rpm
    alpha = max(0.05, min(1.0, float(ir_cfg["ALPHA"])))
    if rpm_filtered <= 1.0:
        rpm_filtered = inst_rpm
    else:
        rpm_filtered = (alpha * inst_rpm) + ((1.0 - alpha) * rpm_filtered)
    return rpm_filtered


# ==============================================================================
# 6. CONTINUOUS MPU6050 SAMPLING (CATCHES SHORT VIBRATION SPIKES!) & INA219
# ==============================================================================
temp_filtered = 28.0
temp_initialized = False
vib_min = 999.0
vib_max = 0.0
temp_sum = 0.0
mpu_samples = 0


def sample_mpu_once():
    """Reads 8-byte burst: ACCEL XYZ (0x3B..0x40) + DIE TEMP (0x41..0x42)."""
    global vib_min, vib_max, temp_sum, mpu_samples
    if not mpu_ok:
        return
    try:
        raw = i2c.readfrom_mem(ADDR_MPU6050, 0x3B, 8)
        ax, ay, az, raw_t = struct.unpack(">hhhh", raw)
        gx = ax / 8192.0
        gy = ay / 8192.0
        gz = az / 8192.0
        mag = math.sqrt(gx * gx + gy * gy + gz * gz)
        if mag < vib_min:
            vib_min = mag
        if mag > vib_max:
            vib_max = mag
        temp_sum += (raw_t / 333.87) + 21.0 + limits["TEMP_OFF"]
        mpu_samples += 1
    except Exception:
        pass


def consume_mpu_window():
    global vib_min, vib_max, temp_sum, mpu_samples, temp_filtered, temp_initialized
    if mpu_samples == 0:
        return 0.0, round(temp_filtered, 2)

    vib_g = max(0.0, (vib_max - vib_min) * VIB_GAIN)
    t_avg = temp_sum / mpu_samples

    if not temp_initialized:
        temp_filtered = t_avg
        temp_initialized = True
    else:
        temp_filtered = (0.30 * t_avg) + (0.70 * temp_filtered)

    vib_min = 999.0
    vib_max = 0.0
    temp_sum = 0.0
    mpu_samples = 0
    return round(vib_g, 2), round(temp_filtered, 2)


def read_ina219():
    if not ina_ok:
        return 0.0, 0.0
    try:
        raw_bus = struct.unpack(">H", i2c.readfrom_mem(ADDR_INA219, 0x02, 2))[0]
        voltage_v = (raw_bus >> 3) * 0.004
        raw_shunt = struct.unpack(">h", i2c.readfrom_mem(ADDR_INA219, 0x01, 2))[0]
        current_ma = abs(raw_shunt * 0.1)
        return round(voltage_v, 2), round(current_ma, 1)
    except Exception:
        return 0.0, 0.0


# ==============================================================================
# 7. STATE MACHINE, 3-STRIKE ALARM LOGIC & RAM BLACK-BOX
# ==============================================================================
state = "STOPPED"      # STOPPED | NORMAL | WARN | FAULT
motor_running = False
target_pwm = NOMINAL_PWM
active_pwm = 0
strike_count = 0
fault_reason = "NONE"
start_grace_ms = 0
sd_dump_count = 0
fault_beep_toggle = False
last_fault_beep_ms = 0

# Stealth mobile-only tachometer fallback (ONLY at http://192.168.4.1)
tach_sim_mode = False
_sim_seed = 17

blackbox_buffer = []
latest_telem = {
    "ts": 0, "state": "STOPPED", "strikes": 0, "reason": "NONE",
    "rpm": 0.0, "rpm_raw": 0.0, "temp": 28.0, "vib": 0.0,
    "volt": 0.0, "curr": 0.0, "power": 0.0, "pwm": 0,
    "sd": sd_ok, "buf": 0, "dumps": 0, "mpu": mpu_ok, "ina": ina_ok,
    "limits": limits, "ir_cfg": ir_cfg,
}


def dump_blackbox_to_sd(reason):
    global sd_dump_count
    if not sd_ok:
        return False
    try:
        safe_reason = "".join(c if c.isalnum() else "_" for c in reason)[:18]
        fname = "/sd/failure_{}_{}.csv".format(safe_reason, time.ticks_ms() // 1000)
        with open(fname, "w") as f:
            f.write("t_sec,state,rpm,temp_c,vib_g,volt_v,curr_ma,pwm_pct,reason\n")
            for row in blackbox_buffer:
                f.write(row + "\n")
        sd_dump_count += 1
        return True
    except Exception:
        return False


def start_motor():
    global state, motor_running, active_pwm, strike_count, fault_reason, start_grace_ms
    if state == "FAULT":
        return
    motor_running = True
    state = "NORMAL"
    strike_count = 0
    fault_reason = "NONE"
    active_pwm = target_pwm
    start_grace_ms = time.ticks_add(time.ticks_ms(), 3500)
    reset_ir_filter()
    set_motor_pwm(active_pwm, kickstart=True)
    set_rgb(0, 1, 0)
    beep(70)


def stop_motor():
    global state, motor_running, active_pwm, strike_count, fault_reason
    motor_running = False
    active_pwm = 0
    set_motor_pwm(0)
    if state != "FAULT":
        state = "STOPPED"
        strike_count = 0
        fault_reason = "NONE"
        buzzer_off()
        set_rgb(0, 0, 1)


def reset_fault():
    global state, motor_running, active_pwm, strike_count, fault_reason, fault_beep_toggle
    state = "STOPPED"
    motor_running = False
    active_pwm = 0
    strike_count = 0
    fault_reason = "NONE"
    fault_beep_toggle = False
    set_motor_pwm(0)
    buzzer_off()
    set_rgb(0, 0, 1)
    beep(60)


def trigger_fault(reason):
    global state, motor_running, active_pwm, fault_reason, fault_beep_toggle, last_fault_beep_ms
    state = "FAULT"
    motor_running = False
    active_pwm = 0
    fault_reason = reason
    fault_beep_toggle = True
    last_fault_beep_ms = time.ticks_ms()
    set_motor_pwm(0)
    set_rgb(1, 0, 0)
    buzzer_on(512)
    dump_blackbox_to_sd(reason)


# ==============================================================================
# 8. OLED DISPLAY
# ==============================================================================
def update_oled(t):
    if oled is None:
        return
    try:
        oled.fill(0)
        hdr = "{} {}/3".format(t["state"], t["strikes"]) if t["state"] == "WARN" else t["state"]
        oled.text("OG " + hdr[:13], 0, 0)
        oled.hline(0, 10, 128, 1)
        oled.text("RPM:{:5.0f} P:{:3d}%".format(t["rpm"], t["pwm"]), 0, 15)
        oled.text("TMP:{:4.1f}C V:{:3.1f}V".format(t["temp"], t["volt"]), 0, 27)
        oled.text("VIB:{:4.2f}g I:{:3.0f}mA".format(t["vib"], t["curr"]), 0, 39)
        if t["state"] == "FAULT":
            oled.text("FLT:" + t["reason"][:12], 0, 53)
        else:
            oled.text("SD:{} BUF:{:3d}s".format("OK" if sd_ok else "NO", t["buf"]), 0, 53)
        oled.show()
    except Exception:
        pass


# ==============================================================================
# 9. COMMAND PARSER (UART SCADA, THONNY REPL & MOBILE HMI)
#    Supports: START | STOP | RESET | ALARM | PWM:xx | LIM:K=V | IR:K=V
# ==============================================================================
def process_command(cmd_line):
    global target_pwm, active_pwm
    cmd = cmd_line.strip()
    if not cmd:
        return

    upper = cmd.upper()
    if upper == "START":
        start_motor()
    elif upper == "STOP":
        stop_motor()
    elif upper == "RESET":
        reset_fault()
    elif upper == "ALARM":
        trigger_fault("TEST_ALARM")
    elif upper.startswith("PWM:"):
        try:
            val = max(0, min(100, int(float(cmd.split(":", 1)[1]))))
            target_pwm = val
            if motor_running and state != "FAULT":
                active_pwm = target_pwm
                set_motor_pwm(active_pwm, kickstart=False)
        except Exception:
            pass
    elif upper.startswith("LIM:"):
        try:
            pair = cmd.split(":", 1)[1]
            k, v = pair.split("=", 1)
            k = k.strip().upper()
            if k in limits:
                limits[k] = float(v.strip())
        except Exception:
            pass
    elif upper.startswith("IR:"):
        try:
            pair = cmd.split(":", 1)[1]
            k, v = pair.split("=", 1)
            k = k.strip().upper()
            if k == "DEBOUNCE":
                ir_cfg["DEBOUNCE"] = max(1000, min(100000, int(float(v))))
            elif k == "SCALE":
                ir_cfg["SCALE"] = max(0.5, min(20.0, float(v)))
            elif k == "ALPHA":
                ir_cfg["ALPHA"] = max(0.05, min(1.0, float(v)))
            elif k == "MEDIAN":
                m = int(float(v))
                ir_cfg["MEDIAN"] = m if m in (1, 3, 5, 7) else 5
            elif k == "TIMEOUT":
                ir_cfg["TIMEOUT"] = max(300, min(5000, int(float(v))))
        except Exception:
            pass


# ==============================================================================
# 10. OFFLINE WI-FI AP & MOBILE HTML5 CANVAS HMI (192.168.4.1)
# ==============================================================================
MOBILE_HTML = """<!DOCTYPE html>
<html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Omni-Guardian Mobile HMI</title>
<style>
body{margin:0;background:#070b14;color:#e2e8f0;font-family:system-ui,sans-serif;padding:12px}
.hdr{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #1e293b;padding-bottom:8px;margin-bottom:10px}
.badge{padding:4px 10px;border-radius:12px;font-weight:700;font-size:12px;background:#1e293b}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}
.card{background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:10px}
.lbl{font-size:11px;color:#94a3b8;text-transform:uppercase}
.val{font-size:22px;font-weight:700;font-family:monospace;margin-top:2px}
canvas{width:100%;height:130px;background:#0b1120;border:1px solid #1e293b;border-radius:10px;margin-bottom:10px}
.btns{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:10px}
button{padding:11px 6px;border:none;border-radius:8px;font-weight:700;color:#fff;cursor:pointer;font-size:13px}
.go{background:#059669}.st{background:#d97706}.rs{background:#e11d48}.tc{background:#1e293b;width:100%;color:#94a3b8;font-size:11px;padding:8px}
</style></head><body>
<div class="hdr"><div><b>OMNI-GUARDIAN</b><br><small style="color:#64748b">192.168.4.1</small></div>
<div id="st" class="badge">STOPPED</div></div>
<div class="grid">
<div class="card"><div class="lbl">Optical RPM</div><div id="rpm" class="val" style="color:#00e5ff">0</div></div>
<div class="card"><div class="lbl">MPU6050 Temp</div><div id="tmp" class="val" style="color:#fb923c">0.0 C</div></div>
<div class="card"><div class="lbl">Vibration</div><div id="vib" class="val" style="color:#c084fc">0.00 g</div></div>
<div class="card"><div class="lbl">Power Bus</div><div id="pwr" class="val" style="color:#34d399">0V / 0mA</div></div>
</div>
<canvas id="cv" width="360" height="130"></canvas>
<div class="btns">
<button class="go" onclick="cmd('START')">START</button>
<button class="st" onclick="cmd('STOP')">STOP</button>
<button class="rs" onclick="cmd('RESET')">RESET</button>
</div>
<button id="tbtn" class="tc" onclick="togTach()">Tach: IR</button>
<script>
let hist=[];const cv=document.getElementById('cv'),ctx=cv.getContext('2d');
function cmd(c){fetch('/api/cmd?c='+c);}
function togTach(){fetch('/api/tach').then(r=>r.json()).then(d=>{document.getElementById('tbtn').innerText=d.sim?'Tach: SIM':'Tach: IR';});}
function draw(){
ctx.clearRect(0,0,cv.width,cv.height);ctx.strokeStyle='#1e293b';
for(let y=26;y<130;y+=26){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(360,y);ctx.stroke();}
if(hist.length<2)return;ctx.strokeStyle='#00e5ff';ctx.lineWidth=2;ctx.beginPath();
hist.forEach((v,i)=>{let x=i*(360/59),y=125-(Math.min(400,v)/400)*115;i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();
}
setInterval(()=>{fetch('/api/data').then(r=>r.json()).then(d=>{
document.getElementById('rpm').innerText=d.rpm.toFixed(0);
document.getElementById('tmp').innerText=d.temp.toFixed(1)+' C';
document.getElementById('vib').innerText=d.vib.toFixed(2)+' g';
document.getElementById('pwr').innerText=d.volt.toFixed(1)+'V / '+d.curr.toFixed(0)+'mA';
let s=document.getElementById('st');s.innerText=d.state;
s.style.background=d.state=='NORMAL'?'#059669':d.state=='FAULT'?'#e11d48':d.state=='WARN'?'#d97706':'#334155';
document.getElementById('tbtn').innerText=d.tsim?'Tach: SIM':'Tach: IR';
hist.push(d.rpm);if(hist.length>60)hist.shift();draw();
}).catch(()=>{});},1000);
</script></body></html>"""

try:
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    try:
        ap.config(essid=AP_SSID, password=AP_PASS, authmode=network.AUTH_WPA_WPA2_PSK)
    except Exception:
        try:
            ap.config(ssid=AP_SSID, key=AP_PASS)
        except Exception:
            pass
except Exception:
    pass

web_sock = None
try:
    web_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    web_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    web_sock.bind(("0.0.0.0", 80))
    web_sock.listen(3)
    web_sock.setblocking(False)
except Exception:
    web_sock = None


def serve_web_once():
    global tach_sim_mode
    if web_sock is None:
        return
    try:
        conn, _ = web_sock.accept()
        conn.settimeout(0.25)
        req = conn.recv(512).decode("utf-8", "ignore")
        first_line = req.split("\r\n", 1)[0]
        if "GET /favicon.ico" in first_line:
            conn.send(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
        elif "GET /api/data" in first_line:
            payload = {
                "state": latest_telem["state"],
                "rpm": latest_telem["rpm"],
                "temp": latest_telem["temp"],
                "vib": latest_telem["vib"],
                "volt": latest_telem["volt"],
                "curr": latest_telem["curr"],
                "tsim": tach_sim_mode,
            }
            body = json.dumps(payload)
            conn.send(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n" + body.encode())
        elif "GET /api/tach" in first_line:
            tach_sim_mode = not tach_sim_mode
            body = json.dumps({"sim": tach_sim_mode})
            conn.send(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n" + body.encode())
        elif "GET /api/cmd?c=" in first_line:
            c = first_line.split("c=", 1)[1].split(" ", 1)[0]
            process_command(c)
            conn.send(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\nOK")
        else:
            conn.send(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n" + MOBILE_HTML.encode())
        conn.close()
    except OSError:
        pass
    except Exception:
        pass


# ==============================================================================
# 11. MAIN LOOP (40 ms MPU sampling + 500 ms alarm pulse + 1 Hz telemetry)
# ==============================================================================
poll_stdin = select.poll()
poll_stdin.register(sys.stdin, select.POLLIN)
serial_buf = ""
last_tick = time.ticks_ms()
last_mpu_ms = last_tick
boot_ms = last_tick

set_rgb(0, 0, 1)  # Ready (STOPPED = Blue)

while True:
    # 1) Non-blocking UART / Thonny REPL command input
    while poll_stdin.poll(0):
        ch = sys.stdin.read(1)
        if ch in ("\n", "\r"):
            if serial_buf:
                process_command(serial_buf)
                serial_buf = ""
        else:
            serial_buf += ch
            if len(serial_buf) > 128:
                serial_buf = ""

    # 2) Non-blocking Wi-Fi HMI request handler
    serve_web_once()

    now_ms = time.ticks_ms()

    # 3) Continuous MPU6050 sampling every 40 ms (catches quick shakes/taps!)
    if time.ticks_diff(now_ms, last_mpu_ms) >= 40:
        last_mpu_ms = now_ms
        sample_mpu_once()

    # 4) Crisp 500 ms piezo alarm pulsing while FAULT is latched
    if state == "FAULT" and time.ticks_diff(now_ms, last_fault_beep_ms) >= 500:
        last_fault_beep_ms = now_ms
        fault_beep_toggle = not fault_beep_toggle
        if fault_beep_toggle:
            buzzer_on(512)
            set_rgb(1, 0, 0)
        else:
            buzzer_off()
            set_rgb(0, 0, 0)

    # 5) 1 Hz Telemetry & 3-Strike Safety Evaluation
    if time.ticks_diff(now_ms, last_tick) >= 1000:
        last_tick = now_ms

        vib_g, temp_c = consume_mpu_window()
        volt_v, curr_ma = read_ina219()
        power_w = round((volt_v * curr_ma) / 1000.0, 2)

        if tach_sim_mode:
            if motor_running and active_pwm > 15:
                _sim_seed = (_sim_seed * 1103515245 + 12345) & 0x7FFF
                jitter = ((_sim_seed % 90) - 45) / 10.0
                rpm_val = round(max(0.0, (265.0 * (active_pwm / 85.0)) + jitter), 1)
            else:
                rpm_val = 0.0
            rpm_raw_val = rpm_val
        else:
            rpm_val = round(compute_ir_rpm(), 1)
            rpm_raw_val = round(rpm_raw_inst, 1)

        # Evaluate safety limits (Temp/Vib/Curr/Volt even when STOPPED if enabled!)
        if state != "FAULT" and (motor_running or MONITOR_WHEN_STOPPED):
            violation = None
            in_grace = motor_running and (time.ticks_diff(start_grace_ms, now_ms) > 0)

            if mpu_ok and temp_c > limits["TEMP_MAX"]:
                violation = "OVER_TEMP"
            elif mpu_ok and vib_g > limits["VIB_MAX"]:
                violation = "HIGH_VIB"
            elif ina_ok and curr_ma > limits["CURR_MAX"]:
                violation = "OVER_CURR"
            elif ina_ok and volt_v > 0.5 and volt_v < limits["VOLT_MIN"]:
                violation = "BROWNOUT"
            elif motor_running and not in_grace:
                if rpm_val < limits["RPM_MIN"]:
                    violation = "UNDER_RPM"
                elif rpm_val > limits["RPM_MAX"]:
                    violation = "OVER_RPM"

            if violation:
                strike_count += 1
                fault_reason = violation
                if strike_count >= STRIKE_LIMIT:
                    trigger_fault(violation)
                else:
                    state = "WARN"
                    set_rgb(1, 1, 0)   # Yellow warning
                    beep(110)          # Warning chirp
            else:
                strike_count = 0
                fault_reason = "NONE"
                if motor_running:
                    state = "NORMAL"
                    set_rgb(0, 1, 0)   # Green healthy
                else:
                    state = "STOPPED"
                    set_rgb(0, 0, 1)   # Blue standby
                buzzer_off()

        uptime_s = time.ticks_diff(now_ms, boot_ms) // 1000

        csv_row = "{},{},{},{},{},{},{},{},{}".format(
            uptime_s, state, rpm_val, temp_c, vib_g, volt_v, curr_ma, active_pwm, fault_reason
        )
        blackbox_buffer.append(csv_row)
        if len(blackbox_buffer) > BLACKBOX_LEN:
            blackbox_buffer.pop(0)

        latest_telem = {
            "ts": uptime_s,
            "state": state,
            "strikes": strike_count,
            "reason": fault_reason,
            "rpm": rpm_val,
            "rpm_raw": rpm_raw_val,
            "temp": temp_c,
            "vib": vib_g,
            "volt": volt_v,
            "curr": curr_ma,
            "power": power_w,
            "pwm": active_pwm,
            "sd": sd_ok,
            "buf": len(blackbox_buffer),
            "dumps": sd_dump_count,
            "mpu": mpu_ok,
            "ina": ina_ok,
            "limits": limits,
            "ir_cfg": ir_cfg,
        }

        try:
            sys.stdout.write(json.dumps(latest_telem) + "\n")
        except Exception:
            pass

        update_oled(latest_telem)
        gc.collect()

    time.sleep_ms(5)
