import csv
import json
import os
import time
from collections import deque
from datetime import datetime
import serial
import serial.tools.list_ports
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.animation import FuncAnimation
from matplotlib.widgets import Button, Slider

MANUAL_PORT = None
BAUD_RATE = 115200
MAX_POINTS = 60
CSV_FILE = "omni_guardian_telemetry.csv"

# Calibrated industrial thresholds matching main.py (live-editable via GUI sliders)
DEFAULT_PWM = 85
TEMP_MAX = 42.0
RPM_MIN, RPM_MAX = 200, 325
VIB_MAX = 10.0
VOLT_MIN, VOLT_MAX = 5.20, 6.40
NOMINAL_VOLT = 5.80
VOLT_TO_PWM_K = 10.0


def find_esp32_port():
    ports = list(serial.tools.list_ports.comports())
    if MANUAL_PORT:
        return MANUAL_PORT
    non_bt = [p for p in ports if "bluetooth" not in p.description.lower()]
    if not non_bt:
        return None
    for p in non_bt:
        desc = f"{p.description} {p.manufacturer}".lower()
        if any(k in desc for k in ["cp210", "ch340", "ch910", "usb serial", "uart", "silicon labs"]):
            return p.device
    return non_bt[0].device


port_name = find_esp32_port()
if not port_name:
    print("No USB serial port found. Check ESP32 cable.")
    raise SystemExit(1)

try:
    ser = serial.Serial()
    ser.port = port_name
    ser.baudrate = BAUD_RATE
    ser.timeout = 0.05
    ser.dtr = False
    ser.rts = False
    ser.open()
    time.sleep(1.0)
    print(f"Connected on {port_name}")
except serial.SerialException as e:
    print(f"Could not open {port_name}: {e}\nClose Thonny first.")
    raise SystemExit(1)

file_exists = os.path.isfile(CSV_FILE)
csv_fp = open(CSV_FILE, mode="a", newline="", encoding="utf-8")
csv_writer = csv.writer(csv_fp)
if not file_exists:
    csv_writer.writerow(["Time", "Temp_C", "RPM", "Vib_g", "Voltage_V", "Current_mA", "PWM_Pct", "Status"])

t_data = deque(maxlen=MAX_POINTS)
temp_data = deque(maxlen=MAX_POINTS)
rpm_data = deque(maxlen=MAX_POINTS)
vib_data = deque(maxlen=MAX_POINTS)
volt_data = deque(maxlen=MAX_POINTS)

latest = {
    "temp": 0.0,
    "rpm": 0,
    "vib": 0.0,
    "voltage": 0.0,
    "current": 0.0,
    "pwm": DEFAULT_PWM,
    "sd": "NO_CARD",
    "status": "CONNECTING"
}
sample_idx = 0
syncing_ui = False
ramp_active = False
ramp_pwm = DEFAULT_PWM
last_ramp_ts = 0.0

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.size": 8.5,
    "axes.edgecolor": "#cbd5e1",
    "axes.linewidth": 0.9,
})

fig, axes = plt.subplots(2, 2, figsize=(13.6, 8.4))
fig.patch.set_facecolor("#f3f4f6")
plt.subplots_adjust(left=0.06, right=0.96, top=0.88, bottom=0.34, hspace=0.42, wspace=0.18)

title_text = fig.text(
    0.06, 0.945,
    "Omni-Guardian — Industrial SCADA Telemetry & Black-Box Monitor",
    fontsize=12.5,
    fontweight="bold",
    color="#111827"
)
meta_text = fig.text(
    0.06, 0.918,
    f"Port: {port_name}   |   Log: {CSV_FILE}   |   3-Min RAM Pre-Failure Buffer Active",
    fontsize=8.8,
    color="#4b5563"
)
status_text = fig.text(
    0.96, 0.935,
    "CONNECTING",
    ha="right",
    va="center",
    fontsize=10.5,
    fontweight="bold",
    color="#1d4ed8",
    bbox=dict(boxstyle="round,pad=0.35", facecolor="#e0e7ff", edgecolor="#93c5fd", linewidth=1)
)

ax_temp, ax_rpm = axes[0]
ax_vib, ax_volt = axes[1]

for ax in (ax_temp, ax_rpm, ax_vib, ax_volt):
    ax.set_facecolor("#ffffff")
    ax.grid(True, linestyle="-", linewidth=0.6, color="#e5e7eb")
    ax.tick_params(colors="#374151", labelsize=8.5)

# 1. Temperature (Bold Live Trace + Subtle Rolling Average)
line_temp, = ax_temp.plot([], [], color="#c0392b", linewidth=2.1, label="Live (°C)")
line_temp_avg, = ax_temp.plot([], [], color="#f87171", linestyle=":", linewidth=1.4, label="5s Avg")
hline_temp_max = ax_temp.axhline(TEMP_MAX, color="#dc2626", linestyle="--", linewidth=1.1, label=f"Max {TEMP_MAX:.0f}°C")
ax_temp.set_ylim(15, 55)
ax_temp.set_ylabel("°C", color="#374151")
ax_temp.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)

# 2. Motor Speed (0-400 RPM Scale, Dynamic Safe Band 200-325 RPM)
line_rpm, = ax_rpm.plot([], [], color="#1d4ed8", linewidth=2.1, label="Live RPM")
line_rpm_avg, = ax_rpm.plot([], [], color="#60a5fa", linestyle=":", linewidth=1.4, label="5s Avg")
hline_rpm_max = ax_rpm.axhline(RPM_MAX, color="#dc2626", linestyle="--", linewidth=1.1, label=f"Max {RPM_MAX} RPM")
hline_rpm_min = ax_rpm.axhline(RPM_MIN, color="#d97706", linestyle="--", linewidth=1.1, label=f"Min {RPM_MIN} RPM")
rpm_band_patch = ax_rpm.axhspan(RPM_MIN, RPM_MAX, color="#22c55e", alpha=0.11)
ax_rpm.set_ylim(0, 400)
ax_rpm.set_ylabel("RPM", color="#374151")
ax_rpm.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)

# 3. Vibration (Bold Live Trace + Subtle Rolling Average: Max 10.0g)
line_vib, = ax_vib.plot([], [], color="#b45309", linewidth=2.1, label="Live (g)")
line_vib_avg, = ax_vib.plot([], [], color="#fbbf24", linestyle=":", linewidth=1.4, label="5s Avg")
hline_vib_max = ax_vib.axhline(VIB_MAX, color="#dc2626", linestyle="--", linewidth=1.1, label=f"Max {VIB_MAX:.1f}g")
ax_vib.set_ylim(0, 14.0)
ax_vib.set_ylabel("g", color="#374151")
ax_vib.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)

# 4. Supply Voltage (Bold Live Trace + Subtle Rolling Average: Slider Min 5.20V, Max 6.40V)
line_volt, = ax_volt.plot([], [], color="#15803d", linewidth=2.1, label="Live (V)")
line_volt_avg, = ax_volt.plot([], [], color="#4ade80", linestyle=":", linewidth=1.4, label="5s Avg")
ax_volt.axhline(VOLT_MAX, color="#dc2626", linestyle="--", linewidth=1.1, label=f"Max {VOLT_MAX}V")
ax_volt.axhline(VOLT_MIN, color="#d97706", linestyle="--", linewidth=1.1, label=f"Min {VOLT_MIN}V")
ax_volt.axhspan(VOLT_MIN, VOLT_MAX, color="#22c55e", alpha=0.08)
ax_volt.set_ylim(4.0, 7.2)
ax_volt.set_ylabel("Volts", color="#374151")
ax_volt.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)

panel_bg = patches.FancyBboxPatch(
    (0.06, 0.042), 0.90, 0.242,
    boxstyle="round,pad=0.008",
    transform=fig.transFigure,
    facecolor="#ffffff",
    edgecolor="#d1d5db",
    linewidth=1.0,
    zorder=-1
)
fig.patches.append(panel_bg)

fig.text(0.075, 0.262, "LIVE CONTROL & FAULT INJECTION", fontsize=8, fontweight="bold", color="#4b5563")
fig.text(0.415, 0.262, "DYNAMIC THRESHOLD LIMITS (MIN / MAX)", fontsize=8, fontweight="bold", color="#4b5563")
fig.text(0.740, 0.262, "SYSTEM ACTIONS", fontsize=8, fontweight="bold", color="#4b5563")


def send_cmd(cmd_str):
    try:
        if ser and ser.is_open:
            ser.write((cmd_str + "\n").encode("utf-8"))
    except serial.SerialException as e:
        print(f"Serial error: {e}")


# --- COLUMN 1: LIVE CONTROL & FAULT INJECTION SLIDERS ---
ax_s_pwm = plt.axes([0.145, 0.220, 0.21, 0.022], facecolor="#e5e7eb")
ax_s_volt = plt.axes([0.145, 0.170, 0.21, 0.022], facecolor="#e5e7eb")
ax_s_temp = plt.axes([0.145, 0.120, 0.21, 0.022], facecolor="#e5e7eb")
ax_s_vib = plt.axes([0.145, 0.070, 0.21, 0.022], facecolor="#e5e7eb")

s_pwm = Slider(ax_s_pwm, "PWM (%)", 50, 100, valinit=DEFAULT_PWM, valstep=1, color="#2563eb")
s_volt = Slider(ax_s_volt, "Voltage (V)", 4.6, 7.0, valinit=NOMINAL_VOLT, valstep=0.1, color="#16a34a")
s_temp = Slider(ax_s_temp, "Sim Temp", 20.0, 55.0, valinit=32.0, valstep=0.5, color="#dc2626")
s_vib = Slider(ax_s_vib, "Sim Vib (g)", 0.0, 15.0, valinit=4.5, valstep=0.2, color="#d97706")

# --- COLUMN 2: DYNAMIC MIN/MAX THRESHOLD LIMIT SLIDERS ---
ax_l_rmin = plt.axes([0.485, 0.220, 0.20, 0.022], facecolor="#e5e7eb")
ax_l_rmax = plt.axes([0.485, 0.170, 0.20, 0.022], facecolor="#e5e7eb")
ax_l_tmax = plt.axes([0.485, 0.120, 0.20, 0.022], facecolor="#e5e7eb")
ax_l_vmax = plt.axes([0.485, 0.070, 0.20, 0.022], facecolor="#e5e7eb")

s_lim_rmin = Slider(ax_l_rmin, "RPM Min", 50, 400, valinit=RPM_MIN, valstep=5, color="#d97706")
s_lim_rmax = Slider(ax_l_rmax, "RPM Max", 150, 600, valinit=RPM_MAX, valstep=5, color="#dc2626")
s_lim_tmax = Slider(ax_l_tmax, "Temp Max", 30.0, 60.0, valinit=TEMP_MAX, valstep=0.5, color="#dc2626")
s_lim_vmax = Slider(ax_l_vmax, "Vib Max (g)", 3.0, 18.0, valinit=VIB_MAX, valstep=0.5, color="#dc2626")


def refresh_limit_graphics():
    global rpm_band_patch
    hline_rpm_min.set_ydata([RPM_MIN, RPM_MIN])
    hline_rpm_max.set_ydata([RPM_MAX, RPM_MAX])
    hline_temp_max.set_ydata([TEMP_MAX, TEMP_MAX])
    hline_vib_max.set_ydata([VIB_MAX, VIB_MAX])

    hline_rpm_min.set_label(f"Min {RPM_MIN} RPM")
    hline_rpm_max.set_label(f"Max {RPM_MAX} RPM")
    hline_temp_max.set_label(f"Max {TEMP_MAX:.0f}°C")
    hline_vib_max.set_label(f"Max {VIB_MAX:.1f}g")
    ax_rpm.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)
    ax_temp.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)
    ax_vib.legend(loc="upper left", frameon=True, facecolor="#f9fafb", edgecolor="#e5e7eb", fontsize=7.5)

    try:
        rpm_band_patch.remove()
    except Exception:
        pass
    rpm_band_patch = ax_rpm.axhspan(RPM_MIN, RPM_MAX, color="#22c55e", alpha=0.11)

    ax_rpm.set_ylim(0, max(400, RPM_MAX + 75))
    ax_temp.set_ylim(15, max(55, TEMP_MAX + 10))
    ax_vib.set_ylim(0, max(14.0, VIB_MAX + 4.0))
    fig.canvas.draw_idle()


def on_lim_rmin(val):
    global RPM_MIN
    if syncing_ui:
        return
    RPM_MIN = int(val)
    refresh_limit_graphics()
    send_cmd(f"LIM:RPM_MIN={RPM_MIN}")


def on_lim_rmax(val):
    global RPM_MAX
    if syncing_ui:
        return
    RPM_MAX = int(val)
    refresh_limit_graphics()
    send_cmd(f"LIM:RPM_MAX={RPM_MAX}")


def on_lim_tmax(val):
    global TEMP_MAX
    if syncing_ui:
        return
    TEMP_MAX = float(val)
    refresh_limit_graphics()
    send_cmd(f"LIM:TEMP_MAX={TEMP_MAX:.1f}")


def on_lim_vmax(val):
    global VIB_MAX
    if syncing_ui:
        return
    VIB_MAX = float(val)
    refresh_limit_graphics()
    send_cmd(f"LIM:VIB_MAX={VIB_MAX:.1f}")


s_lim_rmin.on_changed(on_lim_rmin)
s_lim_rmax.on_changed(on_lim_rmax)
s_lim_tmax.on_changed(on_lim_tmax)
s_lim_vmax.on_changed(on_lim_vmax)


def on_pwm_change(val):
    global syncing_ui, ramp_active
    if syncing_ui:
        return
    ramp_active = False
    pwm_val = int(val)
    coupled_v = round(NOMINAL_VOLT + (pwm_val - DEFAULT_PWM) / VOLT_TO_PWM_K, 2)
    syncing_ui = True
    s_volt.set_val(max(4.6, min(7.0, coupled_v)))
    syncing_ui = False
    send_cmd(f"PWM:{pwm_val}")


def on_volt_change(val):
    global syncing_ui, ramp_active
    if syncing_ui:
        return
    ramp_active = False
    v = float(val)
    coupled_pwm = max(50, min(100, int(round(DEFAULT_PWM + (v - NOMINAL_VOLT) * VOLT_TO_PWM_K))))
    syncing_ui = True
    s_pwm.set_val(coupled_pwm)
    syncing_ui = False
    send_cmd(f"SIM:VOLT={v:.2f}")


def on_temp_change(val):
    if not syncing_ui:
        send_cmd(f"SIM:TEMP={val:.1f}")


def on_vib_change(val):
    if not syncing_ui:
        send_cmd(f"SIM:VIB={val:.2f}")


s_pwm.on_changed(on_pwm_change)
s_volt.on_changed(on_volt_change)
s_temp.on_changed(on_temp_change)
s_vib.on_changed(on_vib_change)


def start_ramp(event):
    global ramp_active, ramp_pwm, last_ramp_ts
    ramp_active = True
    ramp_pwm = int(s_pwm.val)
    last_ramp_ts = 0.0


def restore_live(event):
    global syncing_ui, ramp_active
    ramp_active = False
    syncing_ui = True
    s_pwm.set_val(DEFAULT_PWM)
    s_volt.set_val(NOMINAL_VOLT)
    s_temp.set_val(32.0)
    s_vib.set_val(4.5)
    syncing_ui = False
    send_cmd("SIM:CLEAR")


def reset_fault(event):
    global syncing_ui, ramp_active
    ramp_active = False
    syncing_ui = True
    s_pwm.set_val(DEFAULT_PWM)
    s_volt.set_val(NOMINAL_VOLT)
    s_temp.set_val(32.0)
    s_vib.set_val(4.5)
    syncing_ui = False
    send_cmd("RESET")


# --- COLUMN 3: MAIN CONTROL BUTTONS ---
ax_b_start = plt.axes([0.74, 0.210, 0.10, 0.042])
ax_b_stop = plt.axes([0.85, 0.210, 0.10, 0.042])
ax_b_ramp = plt.axes([0.74, 0.158, 0.21, 0.040])
ax_b_live = plt.axes([0.74, 0.108, 0.21, 0.038])
ax_b_reset = plt.axes([0.74, 0.058, 0.21, 0.038])

btn_start = Button(ax_b_start, "Start", color="#e5e7eb", hovercolor="#d1d5db")
btn_stop = Button(ax_b_stop, "Stop", color="#e5e7eb", hovercolor="#d1d5db")
btn_ramp = Button(ax_b_ramp, "Ramp PWM (>90%)", color="#e0e7ff", hovercolor="#c7d2fe")
btn_live = Button(ax_b_live, "Live Sensors", color="#f3f4f6", hovercolor="#e5e7eb")
btn_reset = Button(ax_b_reset, "Reset Fault", color="#fee2e2", hovercolor="#fecaca")

btn_start.on_clicked(lambda e: send_cmd("START"))
btn_stop.on_clicked(lambda e: send_cmd("STOP"))
btn_ramp.on_clicked(start_ramp)
btn_live.on_clicked(restore_live)
btn_reset.on_clicked(reset_fault)


def moving_average(data_deque, window=5):
    lst = list(data_deque)
    if not lst:
        return []
    res = []
    for i in range(len(lst)):
        w_slice = lst[max(0, i - window + 1):i + 1]
        res.append(sum(w_slice) / len(w_slice))
    return res


def update(frame):
    global sample_idx, ramp_active, ramp_pwm, last_ramp_ts, syncing_ui

    if ramp_active and (time.time() - last_ramp_ts) >= 1.0:
        last_ramp_ts = time.time()
        ramp_pwm = min(98, ramp_pwm + 3)
        syncing_ui = True
        s_pwm.set_val(ramp_pwm)
        s_volt.set_val(round(NOMINAL_VOLT + (ramp_pwm - DEFAULT_PWM) / VOLT_TO_PWM_K, 2))
        syncing_ui = False
        send_cmd(f"PWM:{ramp_pwm}")
        if str(latest.get("status", "")).upper() == "OVERRPM":
            ramp_active = False

    try:
        while ser.in_waiting:
            raw = ser.readline().decode("utf-8", errors="ignore").strip()
            if raw.startswith("{") and raw.endswith("}"):
                try:
                    pkt = json.loads(raw)
                    latest.update(pkt)
                    sample_idx += 1
                    t_data.append(sample_idx)
                    temp_data.append(float(latest["temp"]))
                    rpm_data.append(float(latest["rpm"]))
                    vib_data.append(float(latest["vib"]))
                    volt_data.append(float(latest["voltage"]))

                    csv_writer.writerow([
                        datetime.now().strftime("%H:%M:%S"),
                        latest["temp"],
                        latest["rpm"],
                        latest["vib"],
                        latest["voltage"],
                        latest["current"],
                        latest.get("pwm", DEFAULT_PWM),
                        latest["status"]
                    ])
                    csv_fp.flush()
                except (ValueError, KeyError):
                    pass
    except serial.SerialException:
        status_text.set_text("DISCONNECTED")
        status_text.set_color("#b91c1c")
        status_text.get_bbox_patch().set_facecolor("#fee2e2")
        return line_temp, line_temp_avg, line_rpm, line_rpm_avg, line_vib, line_vib_avg, line_volt, line_volt_avg

    if not t_data:
        return line_temp, line_temp_avg, line_rpm, line_rpm_avg, line_vib, line_vib_avg, line_volt, line_volt_avg

    x_vals = list(t_data)
    x_min = max(0, x_vals[-1] - MAX_POINTS)
    x_max = max(MAX_POINTS, x_vals[-1] + 2)

    for ax in (ax_temp, ax_rpm, ax_vib, ax_volt):
        ax.set_xlim(x_min, x_max)

    t_list, r_list, v_list, vo_list = list(temp_data), list(rpm_data), list(vib_data), list(volt_data)
    line_temp.set_data(x_vals, t_list)
    line_temp_avg.set_data(x_vals, moving_average(temp_data))

    line_rpm.set_data(x_vals, r_list)
    line_rpm_avg.set_data(x_vals, moving_average(rpm_data))

    line_vib.set_data(x_vals, v_list)
    line_vib_avg.set_data(x_vals, moving_average(vib_data))

    line_volt.set_data(x_vals, vo_list)
    line_volt_avg.set_data(x_vals, moving_average(volt_data))

    peak_r = max(r_list[-15:]) if r_list else 0
    target_ymax = max(400, RPM_MAX + 75, int(peak_r + 50))
    cur_ymin, cur_ymax = ax_rpm.get_ylim()
    if abs(target_ymax - cur_ymax) > 20:
        ax_rpm.set_ylim(0, target_ymax)

    avg_t = sum(t_list) / len(t_list) if t_list else 0
    avg_r = sum(r_list) / len(r_list) if r_list else 0
    avg_v = sum(v_list) / len(v_list) if v_list else 0
    avg_vo = sum(vo_list) / len(vo_list) if vo_list else 0

    ax_temp.set_title(f"Temp: {latest['temp']:.1f}°C (Avg: {avg_t:.1f}°) | Limit: {TEMP_MAX:.0f}°C", loc="left", fontsize=9, fontweight="bold", color="#111827")
    ax_rpm.set_title(f"Speed: {latest['rpm']} RPM (Avg: {avg_r:.0f}) | Window: {RPM_MIN}–{RPM_MAX} RPM", loc="left", fontsize=9, fontweight="bold", color="#111827")
    ax_vib.set_title(f"Vibration: {latest['vib']:.2f}g (Avg: {avg_v:.2f}g) | Limit: {VIB_MAX:.1f}g", loc="left", fontsize=9, fontweight="bold", color="#111827")
    ax_volt.set_title(f"Supply: {latest['voltage']:.2f}V (Avg: {avg_vo:.2f}V) | {latest['current']:.0f}mA", loc="left", fontsize=9, fontweight="bold", color="#111827")

    state = str(latest["status"]).upper()
    sd_tag = latest.get("sd", "NO_CARD")
    meta_text.set_text(f"Port: {port_name}   |   SD Card: {sd_tag}   |   3-Min RAM Pre-Failure Buffer Active")

    if state.startswith("WARN_"):
        status_text.set_text(state)
        status_text.set_color("#92400e")
        status_text.get_bbox_patch().set_facecolor("#fef3c7")
        status_text.get_bbox_patch().set_edgecolor("#f59e0b")
    elif state in ("OVERHEAT", "VIB_FAULT", "OVERVOLT", "UNDERVOLT", "OVERRPM", "UNDERRPM", "OVERCURR"):
        status_text.set_text(f"FAULT: {state}")
        status_text.set_color("#991b1b")
        status_text.get_bbox_patch().set_facecolor("#fee2e2")
        status_text.get_bbox_patch().set_edgecolor("#ef4444")
    elif state == "STOPPED":
        status_text.set_text("STOPPED")
        status_text.set_color("#374151")
        status_text.get_bbox_patch().set_facecolor("#e5e7eb")
        status_text.get_bbox_patch().set_edgecolor("#9ca3af")
    else:
        status_text.set_text("NORMAL")
        status_text.set_color("#166534")
        status_text.get_bbox_patch().set_facecolor("#dcfce7")
        status_text.get_bbox_patch().set_edgecolor("#4ade80")

    return line_temp, line_temp_avg, line_rpm, line_rpm_avg, line_vib, line_vib_avg, line_volt, line_volt_avg


ani = FuncAnimation(fig, update, interval=300, blit=False, cache_frame_data=False)

try:
    plt.show()
finally:
    csv_fp.close()
    if ser and ser.is_open:
        ser.close()
