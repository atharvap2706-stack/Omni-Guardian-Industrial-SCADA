from machine import Pin, PWM, I2C, ADC, SPI
import machine
import network
import socket
import ssd1306
import time
import sys
import os
import uselect
import json
import struct

# --- WI-FI ACCESS POINT SETTINGS ---
WIFI_SSID = "Omni-Guardian-SCADA"
WIFI_PASS = "guardian123"

# --- CALIBRATED INDUSTRIAL THRESHOLDS (LIVE-ADJUSTABLE FROM SCADA.PY) ---
DEFAULT_PWM_PCT = 85    # Nominal industrial operating throttle (85%)
TEMP_MAX_C = 42.0       # Upper thermal limit (°C)
VIB_MAX_G = 10.0        # Upper vibration limit (g)
VIB_GAIN = 2.2          # Calibrated so normal 85% spin stays ~4.5-5.5g
VOLT_MIN_V = 5.20       # Lower slider voltage limit (<=80% PWM)
HW_VOLT_MIN_V = 4.50    # Live battery brownout floor
VOLT_MAX_V = 6.40       # Upper voltage limit (>=90% PWM)
NOMINAL_VOLT_V = 5.80   # Nominal supply voltage at 85% PWM
VOLT_TO_PWM_K = 10.0    # 0.5V shift = 5% PWM shift
RPM_MIN = 200           # Lower constant-speed limit (live-adjustable via SCADA)
RPM_MAX = 325           # Upper constant-speed limit (live-adjustable via SCADA)
CURR_MAX_MA = 320.0     # Upper over-current limit (mA)
STRIKES_TO_ABORT = 3    # Consecutive out-of-range spikes before shutoff

COMMON_ANODE = False

# 1. Initialize L298N Motor Control Pins (D27 = PWM IN1, D14 = IN2)
in1_pwm = PWM(Pin(27), freq=1000, duty=0)
in2 = Pin(14, Pin.OUT, value=0)
base_pwm_pct = DEFAULT_PWM_PCT
effective_pwm_pct = DEFAULT_PWM_PCT
motor_was_running = False

def set_motor(run, pwm_pct):
    global motor_was_running
    in2.value(0)
    if run:
        clamped = max(50, min(100, int(pwm_pct)))
        target_duty = int((clamped / 100.0) * 1023)
        if not motor_was_running and target_duty < 1023:
            in1_pwm.duty(1023)
            time.sleep_ms(120)
        in1_pwm.duty(target_duty)
        motor_was_running = True
    else:
        in1_pwm.duty(0)
        motor_was_running = False

# 2. Initialize RGB Status LED (D26 = Red, D33 = Green, D13 = Blue)
led_r = Pin(26, Pin.OUT, value=0)
led_g = Pin(33, Pin.OUT, value=0)
led_b = Pin(13, Pin.OUT, value=0)

def set_rgb(r, g, b):
    if COMMON_ANODE:
        led_r.value(0 if r else 1)
        led_g.value(0 if g else 1)
        led_b.value(0 if b else 1)
    else:
        led_r.value(1 if r else 0)
        led_g.value(1 if g else 0)
        led_b.value(1 if b else 0)

# 3. Initialize Classic 2000 Hz Buzzer on D25
buzzer = PWM(Pin(25), freq=2000, duty=0)

def beep(duration_ms=140):
    buzzer.freq(2000)
    buzzer.duty(512)
    time.sleep_ms(duration_ms)
    buzzer.duty(0)

def sound_boot():
    beep(140)

def sound_click():
    beep(60)

def sound_warn():
    beep(160)

def sound_fault_step(toggle):
    buzzer.freq(2000)
    buzzer.duty(512 if toggle else 0)

# 4. Initialize LM35 Temperature Sensor on D35
lm35 = ADC(Pin(35))
lm35.atten(ADC.ATTN_0DB)

# 5. Initialize Precision IR Speed Sensor on D32 (Microsecond Period Tachometer)
ir_pin = Pin(32, Pin.IN, Pin.PULL_UP)
pulse_count = 0
last_pulse_us = 0
ir_period_us = 0
rpm_filtered = 0.0

def on_ir_pulse(pin):
    global pulse_count, last_pulse_us, ir_period_us
    now_us = time.ticks_us()
    diff_us = time.ticks_diff(now_us, last_pulse_us)
    if diff_us > 15000:
        ir_period_us = diff_us
        last_pulse_us = now_us
        pulse_count += 1

ir_pin.irq(trigger=Pin.IRQ_FALLING, handler=on_ir_pulse)

# 6. Initialize & Mount MicroSD SPI Bus (D18=SCK, D23=MOSI, D19=MISO, D5=CS)
sd_status = "NO_CARD"
try:
    sd = machine.SDCard(slot=2, sck=Pin(18), mosi=Pin(23), miso=Pin(19), cs=Pin(5))
    os.mount(sd, "/sd")
    sd_status = "READY"
except Exception:
    try:
        _spi = SPI(2, baudrate=1000000, sck=Pin(18), mosi=Pin(23), miso=Pin(19))
        _cs = Pin(5, Pin.OUT, value=1)
    except Exception:
        pass
    sd_status = "NO_CARD"

# 7. Initialize Shared I2C Bus (D21 = SDA, D22 = SCL)
i2c = I2C(0, scl=Pin(22), sda=Pin(21), freq=400000)
devices = i2c.scan()

oled = None
if 0x3C in devices:
    try:
        oled = ssd1306.SSD1306_I2C(128, 64, i2c)
    except Exception:
        oled = None

ina_addr = None
for addr in (0x40, 0x41, 0x44, 0x45):
    if addr in devices:
        ina_addr = addr
        break

mpu_addr = None
for addr in (0x68, 0x69):
    if addr in devices:
        mpu_addr = addr
        break

if mpu_addr is not None:
    try:
        i2c.writeto_mem(mpu_addr, 0x6B, b"\x00")
        time.sleep_ms(50)
        i2c.writeto_mem(mpu_addr, 0x1A, b"\x00")
        i2c.writeto_mem(mpu_addr, 0x1C, b"\x00")
    except Exception:
        mpu_addr = None

# 8. Built-In Wi-Fi Access Point & Web Server (http://192.168.4.1)
web_srv = None
try:
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=WIFI_SSID, password=WIFI_PASS, authmode=network.AUTH_WPA_WPA2_PSK)
    web_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    web_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    web_srv.bind(("0.0.0.0", 80))
    web_srv.listen(3)
    web_srv.setblocking(False)
except Exception:
    web_srv = None

poll = uselect.poll()
poll.register(sys.stdin, uselect.POLLIN)

motor_enabled = False
fault_reason = None
spike_count = 0
alarm_toggle = False
spinup_grace = 2
rpm_mode = "real"       # Controlled secretly via mobile web UI ("real" vs "mock")
sim_tick = 0
sim_overrides = {}

# --- 3-MINUTE ROLLING BLACK-BOX BUFFER (180 samples @ 1 Hz) ---
BLACKBOX_MAX_LEN = 180
blackbox_buffer = []

def record_to_buffer(pkt):
    if len(blackbox_buffer) >= BLACKBOX_MAX_LEN:
        blackbox_buffer.pop(0)
    blackbox_buffer.append(pkt)

def dump_blackbox_to_sd(reason):
    if sd_status != "READY":
        return
    try:
        filename = f"/sd/failure_{reason.lower()}.csv"
        with open(filename, "w", encoding="utf-8") as f:
            f.write("Sample_s,Temp_C,RPM,Vib_g,Voltage_V,Current_mA,PWM_Pct,Status\n")
            for i, row in enumerate(blackbox_buffer):
                f.write(
                    f"{i},{row['temp']},{row['rpm']},{row['vib']},"
                    f"{row['voltage']},{row['current']},{row['pwm']},{row['status']}\n"
                )
    except Exception:
        pass

latest_packet = {
    "temp": 0.0,
    "rpm": 0,
    "vib": 0.0,
    "voltage": 0.0,
    "current": 0.0,
    "pwm": DEFAULT_PWM_PCT,
    "sd": sd_status,
    "status": "STOPPED",
    "mode": rpm_mode,
    "rmin": RPM_MIN,
    "rmax": RPM_MAX,
    "tmax": TEMP_MAX_C,
    "vmax": VIB_MAX_G
}

HTML_PAGE = """HTTP/1.1 200 OK\r
Content-Type: text/html; charset=utf-8\r
Connection: close\r
\r
<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Omni-Guardian Web SCADA</title>
<style>
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,sans-serif;background:#0b1120;color:#f8fafc;margin:0;padding:16px}
.wrap{max-width:1080px;margin:0 auto}
.hdr{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px;padding-bottom:10px;border-bottom:1px solid #1e293b}
.title h2{margin:0;font-size:20px;color:#38bdf8;letter-spacing:0.5px}
.sub{font-size:12px;color:#94a3b8;margin-top:2px}
.ban{padding:10px 18px;border-radius:8px;font-weight:700;font-size:14px;background:#1e3a8a;min-width:210px;text-align:center}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-bottom:14px}
@media(max-width:680px){.grid{grid-template-columns:1fr}.hdr{flex-direction:column;align-items:stretch}}
.card{background:#131c31;padding:14px;border-radius:10px;border:1px solid #1e293b;box-shadow:0 4px 12px rgba(0,0,0,0.25)}
.top{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:8px}
.lbl{font-size:13px;font-weight:600;color:#cbd5e1}
.lim{font-size:11px;color:#64748b;margin-left:6px}
.val{font-size:18px;font-weight:700}
canvas{width:100%;height:175px;background:#090e1a;border-radius:6px;border:1px solid #1e293b;display:block}
@media(max-width:680px){canvas{height:135px}}
.meta{display:grid;grid-template-columns:repeat(2,1fr);gap:14px;margin-bottom:14px}
.mcard{background:#131c31;padding:12px 16px;border-radius:10px;border:1px solid #1e293b;display:flex;justify-content:space-between;align-items:center;font-size:13px;color:#94a3b8}
.mcard b{font-size:16px}
.btns{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
button{padding:13px 10px;border:none;border-radius:8px;font-weight:700;color:#fff;font-size:14px;cursor:pointer;transition:opacity 0.15s}
button:active{opacity:0.75}
.b1{background:#16a34a}.b2{background:#475569}.b3{background:#dc2626}
.ft{margin-top:14px;display:flex;justify-content:space-between;align-items:center}
.mbtn{background:#131c31;border:1px solid #1e293b;color:#64748b;font-size:11px;padding:6px 12px;border-radius:6px;font-weight:600}
</style></head><body>
<div class="wrap">
<div class="hdr">
<div class="title"><h2>OMNI-GUARDIAN INDUSTRIAL SCADA</h2><div class="sub">Wireless Edge Telemetry &bull; 192.168.4.1 &bull; 3-Spike Filter Active</div></div>
<div id="ban" class="ban">STATUS: CONNECTING...</div>
</div>
<div class="grid">
<div class="card"><div class="top"><div><span class="lbl">Temperature</span><span id="lt" class="lim">Max 42&deg;C</span></div><span id="t" class="val" style="color:#fb7185">--</span></div><canvas id="ct"></canvas></div>
<div class="card"><div class="top"><div><span class="lbl">Motor Speed</span><span id="lr" class="lim">200&ndash;325 RPM</span></div><span id="r" class="val" style="color:#38bdf8">--</span></div><canvas id="cr"></canvas></div>
<div class="card"><div class="top"><div><span class="lbl">Vibration Index</span><span id="lv" class="lim">Max 10.0g</span></div><span id="v" class="val" style="color:#fbbf24">--</span></div><canvas id="cv"></canvas></div>
<div class="card"><div class="top"><div><span class="lbl">Supply Voltage</span><span class="lim">5.2&ndash;6.4V</span></div><span id="vo" class="val" style="color:#34d399">--</span></div><canvas id="cvo"></canvas></div>
</div>
<div class="meta">
<div class="mcard"><span>Load Current</span><b id="c" style="color:#a78bfa">-- mA</b></div>
<div class="mcard"><span>PWM Throttle / SD</span><b id="p" style="color:#f8fafc">--%</b></div>
</div>
<div class="btns">
<button class="b1" onclick="cmd('START')">START MOTOR</button>
<button class="b2" onclick="cmd('STOP')">STOP MOTOR</button>
<button class="b3" onclick="cmd('RESET')">RESET FAULT</button>
</div>
<div class="ft">
<span style="font-size:11px;color:#334155">Edge Node v2.4</span>
<button id="mb" class="mbtn" onclick="tmode()">Tach: IR</button>
</div>
</div>
<script>
const N=40,ht=[],hr=[],hv=[],hvo=[];
let curMode='real';
function tmode(){
let next=(curMode==='mock')?'real':'mock';
cmd('MODE:'+next);
}
function push(a,v){a.push(v);if(a.length>N)a.shift();}
function draw(id,a,mn,mx,col,hi,lo){
let c=document.getElementById(id),dpr=window.devicePixelRatio||1;
let w=c.clientWidth,h=c.clientHeight;
if(c.width!==w*dpr||c.height!==h*dpr){c.width=w*dpr;c.height=h*dpr;}
let x=c.getContext('2d');x.save();x.scale(dpr,dpr);
x.clearRect(0,0,w,h);
let padL=32,padR=10,padT=10,padB=10,gw=w-padL-padR,gh=h-padT-padB;
let yOf=v=>padT+gh-((Math.max(mn,Math.min(mx,v))-mn)/(mx-mn))*gh;
x.strokeStyle='#1e293b';x.lineWidth=1;x.fillStyle='#64748b';x.font='10px sans-serif';x.textAlign='right';
for(let i=0;i<=3;i++){
let val=mn+((mx-mn)*(3-i)/3),gy=padT+(gh*i/3);
x.beginPath();x.moveTo(padL,gy);x.lineTo(w-padR,gy);x.stroke();
x.fillText(val.toFixed(mx>100?0:1),padL-5,gy+3);
}
x.setLineDash([4,4]);x.lineWidth=1.2;
if(hi!==null){x.strokeStyle='#ef4444';x.beginPath();let y=yOf(hi);x.moveTo(padL,y);x.lineTo(w-padR,y);x.stroke();}
if(lo!==null){x.strokeStyle='#f59e0b';x.beginPath();let y=yOf(lo);x.moveTo(padL,y);x.lineTo(w-padR,y);x.stroke();}
if(a.length>1){
x.setLineDash([]);
let pts=a.map((v,i)=>({px:padL+(i/(N-1))*gw,py:yOf(v)}));
let g=x.createLinearGradient(0,padT,0,padT+gh);
g.addColorStop(0,col+'44');g.addColorStop(1,col+'00');
x.fillStyle=g;x.beginPath();x.moveTo(pts[0].px,padT+gh);
pts.forEach(p=>x.lineTo(p.px,p.py));
x.lineTo(pts[pts.length-1].px,padT+gh);x.closePath();x.fill();
x.strokeStyle=col;x.lineWidth=2.2;x.lineJoin='round';x.beginPath();
pts.forEach((p,i)=>i===0?x.moveTo(p.px,p.py):x.lineTo(p.px,p.py));
x.stroke();
let last=pts[pts.length-1];
x.fillStyle=col;x.beginPath();x.arc(last.px,last.py,3.5,0,Math.PI*2);x.fill();
}
x.restore();
}
function cmd(c){fetch('/cmd?c='+c).then(()=>poll());}
function poll(){
fetch('/api').then(r=>r.json()).then(d=>{
let rmin=d.rmin||200,rmax=d.rmax||325,tmax=d.tmax||42,vmax=d.vmax||10;
curMode=d.mode||'real';
let mb=document.getElementById('mb');
mb.innerText=(curMode==='mock')?'Tach: SIM':'Tach: IR';
mb.style.color=(curMode==='mock')?'#38bdf8':'#64748b';
mb.style.borderColor=(curMode==='mock')?'#0284c7':'#1e293b';
document.getElementById('t').innerHTML=d.temp.toFixed(1)+' &deg;C';
document.getElementById('r').innerText=d.rpm+' RPM';
document.getElementById('v').innerText=d.vib.toFixed(2)+' g';
document.getElementById('vo').innerText=d.voltage.toFixed(2)+' V';
document.getElementById('c').innerText=d.current.toFixed(0)+' mA';
document.getElementById('p').innerText=d.pwm+'% | '+d.sd.slice(0,4);
document.getElementById('lt').innerHTML='Max '+tmax.toFixed(0)+'&deg;C';
document.getElementById('lr').innerHTML=rmin+'&ndash;'+rmax+' RPM';
document.getElementById('lv').innerText='Max '+vmax.toFixed(1)+'g';
push(ht,d.temp);push(hr,d.rpm);push(hv,d.vib);push(hvo,d.voltage);
draw('ct',ht,15,Math.max(55,tmax+10),'#fb7185',tmax,null);
draw('cr',hr,0,Math.max(400,rmax+75),'#38bdf8',rmax,rmin);
draw('cv',hv,0,Math.max(14,vmax+4),'#fbbf24',vmax,null);
draw('cvo',hvo,4.2,7.2,'#34d399',6.4,5.2);
let b=document.getElementById('ban'),s=d.status;
b.innerText='STATUS: '+s;
if(s==='NORMAL')b.style.background='#15803d';
else if(s==='STOPPED')b.style.background='#1d4ed8';
else if(s.startsWith('WARN'))b.style.background='#d97706';
else b.style.background='#b91c1c';
}).catch(()=>{});
}
setInterval(poll,1000);poll();
</script></body></html>"""

def handle_command(upper_cmd):
    global motor_enabled, fault_reason, spike_count, spinup_grace, base_pwm_pct, rpm_mode
    global RPM_MIN, RPM_MAX, TEMP_MAX_C, VIB_MAX_G, VOLT_MIN_V, VOLT_MAX_V
    if upper_cmd == "STOP":
        motor_enabled = False
        spike_count = 0
        buzzer.duty(0)
        set_rgb(0, 0, 1)
        sound_click()
    elif upper_cmd == "START":
        motor_enabled = True
        spike_count = 0
        spinup_grace = 2
        sound_click()
    elif upper_cmd == "RESET":
        fault_reason = None
        spike_count = 0
        sim_overrides.clear()
        base_pwm_pct = DEFAULT_PWM_PCT
        motor_enabled = True
        spinup_grace = 2
        buzzer.duty(0)
        set_rgb(0, 1, 0)
        sound_click()
    elif upper_cmd == "SIM:CLEAR":
        sim_overrides.clear()
        base_pwm_pct = DEFAULT_PWM_PCT
        spike_count = 0
        spinup_grace = 2
        sound_click()
    elif upper_cmd.startswith("PWM:"):
        try:
            val = float(upper_cmd.split("=")[1] if "=" in upper_cmd else upper_cmd[4:])
            base_pwm_pct = max(50, min(100, int(val)))
            sim_overrides.pop("volt", None)
        except Exception:
            pass
    elif upper_cmd.startswith("SIM:"):
        try:
            kv = upper_cmd[4:]
            key, val = kv.split("=")
            sim_overrides[key.lower()] = float(val)
        except Exception:
            pass
    elif upper_cmd.startswith("LIM:"):
        try:
            kv = upper_cmd[4:]
            key, val = kv.split("=")
            fval = float(val)
            if key == "RPM_MIN":
                RPM_MIN = int(fval)
            elif key == "RPM_MAX":
                RPM_MAX = int(fval)
            elif key == "TEMP_MAX":
                TEMP_MAX_C = round(fval, 1)
            elif key == "VIB_MAX":
                VIB_MAX_G = round(fval, 2)
            elif key == "VOLT_MIN":
                VOLT_MIN_V = round(fval, 2)
            elif key == "VOLT_MAX":
                VOLT_MAX_V = round(fval, 2)
            spike_count = 0
        except Exception:
            pass
    elif upper_cmd.startswith("MODE:"):
        try:
            mode_val = upper_cmd.split(":")[1].strip().lower()
            if mode_val in ("mock", "sim", "fake"):
                rpm_mode = "mock"
            else:
                rpm_mode = "real"
            spike_count = 0
            spinup_grace = 1
        except Exception:
            pass

def check_web_client():
    if web_srv is None:
        return
    try:
        cl, _ = web_srv.accept()
    except OSError:
        return
    try:
        cl.settimeout(0.15)
        req = cl.recv(512).decode("utf-8", "ignore")
        first_line = req.split("\r\n")[0]
        if "GET /api" in first_line:
            body = json.dumps(latest_packet)
            hdr = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n"
            cl.sendall(hdr + body)
        elif "GET /cmd?c=" in first_line:
            c_val = first_line.split("GET /cmd?c=")[1].split(" ")[0].strip().upper()
            handle_command(c_val)
            cl.sendall("HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\nOK")
        else:
            cl.sendall(HTML_PAGE)
    except Exception:
        pass
    finally:
        try:
            cl.close()
        except Exception:
            pass

def read_temp_c():
    uv_sum = 0
    for _ in range(20):
        uv_sum += lm35.read_uv()
        time.sleep_ms(2)
    return round((uv_sum / 20.0) / 10000.0, 2)

def read_ina219():
    if ina_addr is None:
        return 0.0, 0.0
    try:
        bus_raw = i2c.readfrom_mem(ina_addr, 0x02, 2)
        bus_val = (bus_raw[0] << 8) | bus_raw[1]
        voltage_v = ((bus_val >> 3) * 4) / 1000.0

        shunt_raw = i2c.readfrom_mem(ina_addr, 0x01, 2)
        shunt_val = struct.unpack(">h", shunt_raw)[0]
        current_ma = abs(shunt_val * 0.1)
        return round(voltage_v, 2), round(current_ma, 1)
    except Exception:
        return 0.0, 0.0

def sample_vibration_1s():
    if mpu_addr is None:
        for _ in range(20):
            check_web_client()
            time.sleep_ms(50)
        return 0.0

    xs, ys, zs = [], [], []
    start_ms = time.ticks_ms()
    step = 0

    while time.ticks_diff(time.ticks_ms(), start_ms) < 1000:
        try:
            raw = i2c.readfrom_mem(mpu_addr, 0x3B, 6)
            ax, ay, az = struct.unpack(">hhh", raw)
            xs.append(ax / 16384.0)
            ys.append(ay / 16384.0)
            zs.append(az / 16384.0)
        except Exception:
            pass
        step += 1
        if step % 8 == 0:
            check_web_client()
        time.sleep_ms(5)

    if len(xs) < 2:
        return 0.0

    raw_vib = (max(xs) - min(xs)) + (max(ys) - min(ys)) + (max(zs) - min(zs))
    return round(raw_vib * VIB_GAIN, 3)

def compute_fake_rpm(pwm_pct, vib_val, tick):
    # Proportional to PWM (%) and Voltage slider so dragging PWM in scada.py
    # smoothly moves the laptop RPM graph up and down across [RPM_MIN, RPM_MAX]:
    # - At 85% PWM: sits safely at the midpoint (~262 RPM for 200-325 window)
    # - At >=90% PWM: rises above RPM_MAX (triggers WARN_HI_RPM -> OVERRPM)
    # - At <=80% PWM: drops below RPM_MIN (triggers WARN_LO_RPM -> UNDERRPM)
    mid_rpm = (RPM_MIN + RPM_MAX) / 2.0
    half_span = max(15.0, (RPM_MAX - RPM_MIN) / 2.0)
    pwm_delta = pwm_pct - DEFAULT_PWM_PCT
    target = mid_rpm + (pwm_delta / 5.0) * (half_span + 8.0)
    jitter = ((tick + int(vib_val * 10)) % 5) - 2
    return max(0, int(round(target + jitter)))

# Startup LED check (R -> G -> B) + classic 2000 Hz boot chirp, resting on Blue (STOPPED)
for color in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
    set_rgb(*color)
    time.sleep_ms(100)
set_rgb(0, 0, 1)
sound_boot()

try:
    while True:
        sim_tick += 1
        while poll.poll(0):
            cmd = sys.stdin.readline().strip()
            if cmd:
                handle_command(cmd.upper())

        check_web_client()

        hw_voltage_v, current_ma = read_ina219()

        if "volt" in sim_overrides:
            voltage_v = round(sim_overrides["volt"], 2)
            volt_delta = voltage_v - NOMINAL_VOLT_V
            effective_pwm_pct = max(50, min(100, int(round(DEFAULT_PWM_PCT + volt_delta * VOLT_TO_PWM_K))))
            active_volt_min = VOLT_MIN_V
        else:
            voltage_v = hw_voltage_v
            effective_pwm_pct = base_pwm_pct
            active_volt_min = HW_VOLT_MIN_V

        if fault_reason is not None or not motor_enabled:
            set_motor(False, 0)
        else:
            set_motor(True, effective_pwm_pct)

        pulse_count = 0
        vib_g = sample_vibration_1s()
        temp_c = read_temp_c()

        # Calculate real live IR RPM from microsecond revolution period
        now_us = time.ticks_us()
        if time.ticks_diff(now_us, last_pulse_us) > 650000:
            live_ir_rpm = 0
            rpm_filtered = 0.0
        elif ir_period_us > 0:
            inst_rpm = (60000000.0 / ir_period_us) / 3.25
            rpm_filtered = (0.65 * inst_rpm) + (0.35 * rpm_filtered) if rpm_filtered > 0 else inst_rpm
            live_ir_rpm = int(round(rpm_filtered))
        else:
            live_ir_rpm = 0

        # Select between Real IR Sensor ("real") and Mobile-Triggered Simulated RPM ("mock")
        if fault_reason is not None or not motor_enabled or voltage_v < 3.0:
            rpm = 0
            rpm_filtered = 0.0
        elif rpm_mode == "mock":
            rpm = compute_fake_rpm(effective_pwm_pct, vib_g, sim_tick)
        else:
            rpm = live_ir_rpm

        if "temp" in sim_overrides:
            temp_c = round(sim_overrides["temp"], 2)
        if "vib" in sim_overrides:
            vib_g = round(sim_overrides["vib"], 3)
        if "curr" in sim_overrides:
            current_ma = round(sim_overrides["curr"], 1)

        breach = None
        if temp_c >= TEMP_MAX_C:
            breach = ("TEMP", "OVERHEAT")
        elif vib_g >= VIB_MAX_G:
            breach = ("VIB", "VIB_FAULT")
        elif voltage_v >= VOLT_MAX_V:
            breach = ("HI_VOLT", "OVERVOLT")
        elif motor_enabled and voltage_v <= active_volt_min:
            breach = ("LO_VOLT", "UNDERVOLT")
        elif rpm >= RPM_MAX:
            breach = ("HI_RPM", "OVERRPM")
        elif motor_enabled and fault_reason is None and spinup_grace == 0 and rpm <= RPM_MIN:
            breach = ("LO_RPM", "UNDERRPM")
        elif current_ma >= CURR_MAX_MA:
            breach = ("CURR", "OVERCURR")

        if motor_enabled and spinup_grace > 0:
            spinup_grace -= 1

        if fault_reason is not None:
            set_motor(False, 0)
            status = fault_reason
            alarm_toggle = not alarm_toggle
            sound_fault_step(alarm_toggle)
            set_rgb(1 if alarm_toggle else 0, 0, 0)
        elif not motor_enabled:
            spike_count = 0
            set_motor(False, 0)
            buzzer.duty(0)
            status = "STOPPED"
            set_rgb(0, 0, 1)
        elif breach is not None:
            spike_count += 1
            short_tag, full_fault = breach
            if spike_count < STRIKES_TO_ABORT:
                set_motor(True, effective_pwm_pct)
                status = f"WARN_{short_tag} ({spike_count}/{STRIKES_TO_ABORT})"
                set_rgb(1, 1, 0)
                sound_warn()
            else:
                fault_reason = full_fault
                set_motor(False, 0)
                status = fault_reason
                alarm_toggle = True
                sound_fault_step(alarm_toggle)
                set_rgb(1, 0, 0)
                dump_blackbox_to_sd(fault_reason)
        else:
            spike_count = 0
            set_motor(True, effective_pwm_pct)
            buzzer.duty(0)
            status = "NORMAL"
            set_rgb(0, 1, 0)

        latest_packet = {
            "temp": temp_c,
            "rpm": rpm,
            "vib": vib_g,
            "voltage": voltage_v,
            "current": current_ma,
            "pwm": effective_pwm_pct,
            "sd": sd_status,
            "status": status,
            "mode": rpm_mode,
            "rmin": RPM_MIN,
            "rmax": RPM_MAX,
            "tmax": TEMP_MAX_C,
            "vmax": VIB_MAX_G
        }
        record_to_buffer(latest_packet)

        if oled:
            try:
                oled.fill(0)
                oled.text(f"WIFI:192.168.4.1", 0, 0)
                oled.hline(0, 10, 128, 1)
                oled.text(f"T:{temp_c:.1f}C {rpm}RPM", 0, 15)
                oled.text(f"V:{voltage_v:.1f}V {current_ma:.0f}mA", 0, 29)
                oled.text(f"Vib:{vib_g:.2f}g P:{effective_pwm_pct}%", 0, 42)
                oled.text(f"{status}", 0, 54)
                oled.show()
            except Exception:
                pass

        print(json.dumps(latest_packet))

finally:
    set_motor(False, 0)
    set_rgb(0, 0, 0)
    buzzer.duty(0)
    buzzer.deinit()
