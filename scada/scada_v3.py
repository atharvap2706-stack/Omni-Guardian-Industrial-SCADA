#!/usr/bin/env python3
"""
Omni-Guardian Desktop SCADA Console (scada_v3.py)
Team Mach-360 | Cross-Platform Python 3 (Windows, macOS, Linux)

Connects to the ESP32 over 115200-baud USB UART JSON (suppressing DTR/RTS
before open so the ESP32 does not unexpectedly reboot when connecting).

Features:
  - 6 chart views: 2x2 Grid, Stacked, RPM, Temp, Vib, Power
  - Motor controls: START, STOP, RESET, and PWM slider
  - Live tuning tabs: LIM: (protection limits) and IR: (tachometer calibration)
  - Automatic CSV historian logging (omni_guardian_telemetry.csv)
  - PNG snapshot export and F11 fullscreen mode
"""

import csv
import datetime
import json
import os
import queue
import threading
import tkinter as tk
from collections import deque
from tkinter import filedialog, messagebox, ttk

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

try:
    import serial
    import serial.tools.list_ports
    SERIAL_AVAILABLE = True
except ImportError:
    serial = None
    SERIAL_AVAILABLE = False

# -- Theme Palette ---------------------------------------------------------
BG = "#060a14"
SURFACE = "#0e1628"
BORDER = "#1d2b49"
TEXT = "#f1f5f9"
MUTED = "#94a3b8"
CYAN = "#22d3ee"
ORANGE = "#fb923c"
VIOLET = "#a78bfa"
GREEN = "#34d399"
AMBER = "#f59e0b"
RED = "#f43f5e"

MAX_SAMPLES = 180
DEFAULT_BAUD = 115200
CSV_LOG_PATH = "omni_guardian_telemetry.csv"
CSV_HEADER = [
    "pc_timestamp", "t_s", "state", "reason", "strikes",
    "rpm", "temp_c", "vib_g", "volt_v", "curr_ma", "pwr_w",
    "pwm_pct", "sd_ok", "sd_file",
]


class OmniGuardianSCADA(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Omni-Guardian Industrial SCADA — Team Mach-360")
        self.geometry("1280x760")
        self.minsize(960, 600)
        self.configure(bg=BG)

        self.fullscreen = False
        self.panel_visible = True
        self.view_mode = tk.StringVar(value="2x2 Grid")

        self.ser = None
        self.rx_thread = None
        self.stop_event = threading.Event()
        self.rx_queue = queue.Queue()
        self.tx_lock = threading.Lock()

        self.hist_t = deque(maxlen=MAX_SAMPLES)
        self.hist_rpm = deque(maxlen=MAX_SAMPLES)
        self.hist_tmp = deque(maxlen=MAX_SAMPLES)
        self.hist_vib = deque(maxlen=MAX_SAMPLES)
        self.hist_curr = deque(maxlen=MAX_SAMPLES)
        self.hist_volt = deque(maxlen=MAX_SAMPLES)

        self.csv_file = None
        self.csv_writer = None
        self.logging_enabled = tk.BooleanVar(value=True)

        self.lim_vars = {
            "temp": tk.StringVar(value="42.0"),
            "vib": tk.StringVar(value="10.0"),
            "curr": tk.StringVar(value="320.0"),
            "volt": tk.StringVar(value="4.50"),
            "rmin": tk.StringVar(value="200"),
            "rmax": tk.StringVar(value="325"),
            "toff": tk.StringVar(value="0.0"),
        }
        self.ir_vars = {
            "ppr": tk.StringVar(value="3.25"),
            "deb": tk.StringVar(value="15.0"),
            "ema": tk.StringVar(value="0.30"),
        }
        self.pwm_var = tk.IntVar(value=85)

        self._setup_styles()
        self._build_ui()
        self._refresh_ports()
        self._rebuild_axes()

        self.bind("<F11>", self._toggle_fullscreen)
        self.bind("<Escape>", self._exit_fullscreen)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.after(100, self._poll_queue)

    def _setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=SURFACE)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("DejaVu Sans", 9))
        style.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=("DejaVu Sans", 8))
        style.configure("TNotebook", background=SURFACE, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(8, 4))
        style.map("TNotebook.Tab", background=[("selected", BORDER)], foreground=[("selected", TEXT)])

    def _build_ui(self):
        top = tk.Frame(self, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        top.pack(fill=tk.X, padx=8, pady=(8, 4))

        left = tk.Frame(top, bg=SURFACE)
        left.pack(side=tk.LEFT, padx=10, pady=6)
        tk.Label(left, text="OMNI-GUARDIAN SCADA", bg=SURFACE, fg=TEXT,
                 font=("DejaVu Sans", 13, "bold")).pack(anchor="w")
        tk.Label(left, text="TEAM MACH-360  |  115200 BAUD JSON TELEMETRY", bg=SURFACE, fg=MUTED,
                 font=("DejaVu Sans", 8)).pack(anchor="w")

        self.state_badge = tk.Label(
            top, text="DISCONNECTED", bg="#1f2937", fg=MUTED,
            font=("DejaVu Sans Mono", 10, "bold"), padx=12, pady=5
        )
        self.state_badge.pack(side=tk.LEFT, padx=16)

        right = tk.Frame(top, bg=SURFACE)
        right.pack(side=tk.RIGHT, padx=10, pady=6)

        self.port_var = tk.StringVar()
        self.port_cb = ttk.Combobox(right, textvariable=self.port_var, width=22, state="readonly")
        self.port_cb.pack(side=tk.LEFT, padx=4)
        self._btn(right, "Refresh", self._refresh_ports).pack(side=tk.LEFT, padx=2)
        self.conn_btn = self._btn(right, "Connect", self._toggle_connect, bg="#0f5132")
        self.conn_btn.pack(side=tk.LEFT, padx=2)
        self._btn(right, "Snapshot PNG", self._save_snapshot).pack(side=tk.LEFT, padx=2)
        self.panel_btn = self._btn(right, "PANEL ◀", self._toggle_panel)
        self.panel_btn.pack(side=tk.LEFT, padx=(6, 0))

        kpi_bar = tk.Frame(self, bg=BG)
        kpi_bar.pack(fill=tk.X, padx=8, pady=4)
        self.kpi_labels = {}
        kpi_defs = [
            ("rpm", "SPEED", "RPM", CYAN),
            ("temp", "DIE TEMP", "°C", ORANGE),
            ("vib", "VIBRATION", "g", VIOLET),
            ("curr", "CURRENT", "mA", GREEN),
            ("volt", "VOLTAGE", "V", CYAN),
            ("pwr", "POWER", "W", GREEN),
        ]
        for key, title, unit, color in kpi_defs:
            card = tk.Frame(kpi_bar, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
            card.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=3)
            tk.Label(card, text=title, bg=SURFACE, fg=MUTED, font=("DejaVu Sans", 8, "bold")).pack(
                anchor="w", padx=8, pady=(5, 0)
            )
            lbl = tk.Label(card, text=f"-- {unit}", bg=SURFACE, fg=color,
                           font=("DejaVu Sans Mono", 14, "bold"))
            lbl.pack(anchor="w", padx=8, pady=(0, 5))
            self.kpi_labels[key] = (lbl, unit)

        body = tk.Frame(self, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        chart_frame = tk.Frame(body, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        chart_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        view_bar = tk.Frame(chart_frame, bg=SURFACE)
        view_bar.pack(fill=tk.X, padx=8, pady=(6, 2))
        tk.Label(view_bar, text="VIEW:", bg=SURFACE, fg=MUTED, font=("DejaVu Sans", 8, "bold")).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        for mode in ("2x2 Grid", "Stacked", "RPM", "Temp", "Vib", "Power"):
            rb = tk.Radiobutton(
                view_bar, text=mode, value=mode, variable=self.view_mode,
                command=self._rebuild_axes, indicatoron=False,
                bg="#15213b", fg=TEXT, selectcolor="#0284c7",
                activebackground="#1e3a5f", activeforeground=TEXT,
                relief=tk.FLAT, padx=10, pady=3, font=("DejaVu Sans", 8, "bold")
            )
            rb.pack(side=tk.LEFT, padx=2)

        tk.Label(view_bar, text="F11: Fullscreen", bg=SURFACE, fg=MUTED,
                 font=("DejaVu Sans", 8)).pack(side=tk.RIGHT)

        self.fig = Figure(figsize=(8.2, 4.8), dpi=100, facecolor=BG)
        self.canvas = FigureCanvasTkAgg(self.fig, master=chart_frame)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self.axes = {}

        self.side_panel = tk.Frame(body, bg=SURFACE, width=290, highlightthickness=1, highlightbackground=BORDER)
        self.side_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        self.side_panel.pack_propagate(False)

        ctrl_box = tk.Frame(self.side_panel, bg=SURFACE)
        ctrl_box.pack(fill=tk.X, padx=10, pady=8)
        tk.Label(ctrl_box, text="MOTOR CONTROL", bg=SURFACE, fg=MUTED,
                 font=("DejaVu Sans", 8, "bold")).pack(anchor="w", pady=(0, 4))
        btn_row = tk.Frame(ctrl_box, bg=SURFACE)
        btn_row.pack(fill=tk.X)
        self._btn(btn_row, "START", lambda: self._send("START"), bg="#0f5132").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2)
        )
        self._btn(btn_row, "STOP", lambda: self._send("STOP"), bg="#4c1d24").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=2
        )
        self._btn(btn_row, "RESET", lambda: self._send("RESET"), bg="#1e3a5f").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0)
        )

        pwm_row = tk.Frame(ctrl_box, bg=SURFACE)
        pwm_row.pack(fill=tk.X, pady=(8, 0))
        tk.Label(pwm_row, text="PWM (%)", bg=SURFACE, fg=MUTED, font=("DejaVu Sans", 8)).pack(side=tk.LEFT)
        self.pwm_lbl = tk.Label(pwm_row, text="85%", bg=SURFACE, fg=CYAN,
                                font=("DejaVu Sans Mono", 9, "bold"))
        self.pwm_lbl.pack(side=tk.RIGHT)
        pwm_scale = tk.Scale(
            ctrl_box, from_=30, to=100, orient=tk.HORIZONTAL, variable=self.pwm_var,
            bg=SURFACE, fg=TEXT, troughcolor=BG, highlightthickness=0, showvalue=False,
            command=lambda v: self.pwm_lbl.config(text=f"{int(float(v))}%")
        )
        pwm_scale.pack(fill=tk.X)
        self._btn(ctrl_box, "Apply PWM", lambda: self._send(f"PWM:{self.pwm_var.get()}")).pack(
            fill=tk.X, pady=(2, 0)
        )

        nb = ttk.Notebook(self.side_panel)
        nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        tab_lim = tk.Frame(nb, bg=SURFACE)
        tab_ir = tk.Frame(nb, bg=SURFACE)
        tab_log = tk.Frame(nb, bg=SURFACE)
        nb.add(tab_lim, text="Limits")
        nb.add(tab_ir, text="IR Tune")
        nb.add(tab_log, text="Log")

        lim_labels = [
            ("temp", "Max Temp (°C)"),
            ("vib", "Max Vib (g)"),
            ("curr", "Max Curr (mA)"),
            ("volt", "Min Volt (V)"),
            ("rmin", "Min RPM"),
            ("rmax", "Max RPM"),
            ("toff", "Temp Offset"),
        ]
        for key, label in lim_labels:
            row = tk.Frame(tab_lim, bg=SURFACE)
            row.pack(fill=tk.X, padx=6, pady=3)
            tk.Label(row, text=label, bg=SURFACE, fg=MUTED, font=("DejaVu Sans", 8)).pack(side=tk.LEFT)
            tk.Entry(row, textvariable=self.lim_vars[key], width=8, bg=BG, fg=TEXT,
                     insertbackground=TEXT, relief=tk.FLAT).pack(side=tk.RIGHT)
        self._btn(tab_lim, "Send LIM: Settings", self._send_limits, bg="#1e3a5f").pack(
            fill=tk.X, padx=6, pady=8
        )

        ir_labels = [
            ("ppr", "Pulses / Rev"),
            ("deb", "Debounce (ms)"),
            ("ema", "EMA Alpha"),
        ]
        for key, label in ir_labels:
            row = tk.Frame(tab_ir, bg=SURFACE)
            row.pack(fill=tk.X, padx=6, pady=5)
            tk.Label(row, text=label, bg=SURFACE, fg=MUTED, font=("DejaVu Sans", 8)).pack(side=tk.LEFT)
            tk.Entry(row, textvariable=self.ir_vars[key], width=8, bg=BG, fg=TEXT,
                     insertbackground=TEXT, relief=tk.FLAT).pack(side=tk.RIGHT)
        self._btn(tab_ir, "Send IR: Calibration", self._send_ir, bg="#1e3a5f").pack(
            fill=tk.X, padx=6, pady=8
        )

        tk.Checkbutton(
            tab_log, text=f"Log CSV ({CSV_LOG_PATH})", variable=self.logging_enabled,
            bg=SURFACE, fg=TEXT, selectcolor=BG, activebackground=SURFACE,
            activeforeground=TEXT, font=("DejaVu Sans", 8)
        ).pack(anchor="w", padx=6, pady=(6, 4))

        self.log_box = tk.Text(
            tab_log, bg=BG, fg=MUTED, font=("DejaVu Sans Mono", 7),
            height=12, relief=tk.FLAT, wrap=tk.WORD
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        self._log("Ready. Select your ESP32 USB port (COMx / cu.usb* / ttyUSB*) and click Connect.")

    def _btn(self, parent, text, cmd, bg="#15213b"):
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg=TEXT,
            activebackground="#1e3a5f", activeforeground=TEXT,
            relief=tk.FLAT, padx=8, pady=4, font=("DejaVu Sans", 8, "bold"), cursor="hand2"
        )

    def _log(self, msg):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_box.insert(tk.END, f"[{ts}] {msg}\n")
        self.log_box.see(tk.END)

    def _toggle_panel(self):
        if self.panel_visible:
            self.side_panel.pack_forget()
            self.panel_btn.config(text="PANEL ▶")
        else:
            self.side_panel.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
            self.panel_btn.config(text="PANEL ◀")
        self.panel_visible = not self.panel_visible

    def _toggle_fullscreen(self, _event=None):
        self.fullscreen = not self.fullscreen
        self.attributes("-fullscreen", self.fullscreen)

    def _exit_fullscreen(self, _event=None):
        if self.fullscreen:
            self.fullscreen = False
            self.attributes("-fullscreen", False)

    def _refresh_ports(self):
        if not SERIAL_AVAILABLE:
            self.port_cb["values"] = []
            self._log("pyserial not installed. Run: pip install -r requirements.txt")
            return
        port_infos = list(serial.tools.list_ports.comports())
        ports = [p.device for p in port_infos]
        self.port_cb["values"] = ports
        if ports and self.port_var.get() not in ports:
            # Auto-prefer common ESP32 USB bridges across Windows, macOS, and Linux
            preferred = [
                p.device for p in port_infos
                if any(tok in (p.device + " " + (p.description or "")).upper()
                       for tok in ("CP210", "CH340", "SLAB", "USB", "ACM"))
            ]
            self.port_var.set(preferred[0] if preferred else ports[0])

    def _toggle_connect(self):
        if self.ser is not None:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        if not SERIAL_AVAILABLE:
            messagebox.showerror("Missing Dependency", "Install pyserial and matplotlib first.")
            return
        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning(
                "No Port Selected",
                "Plug in your ESP32 over USB, click Refresh, and pick a port\n"
                "(Windows: COM3/COM4 | macOS: /dev/cu.SLAB* | Linux: /dev/ttyUSB0)."
            )
            return
        try:
            # Suppress DTR/RTS before opening to prevent unintended ESP32 resets
            s = serial.Serial()
            s.port = port
            s.baudrate = DEFAULT_BAUD
            s.timeout = 0.5
            s.dtr = False
            s.rts = False
            s.open()
            self.ser = s
            self.stop_event.clear()
            self.rx_thread = threading.Thread(target=self._reader_loop, daemon=True)
            self.rx_thread.start()
            self.conn_btn.config(text="Disconnect", bg="#4c1d24")
            self.state_badge.config(text="CONNECTED", bg="#1e3a5f", fg=TEXT)
            self._log(f"Connected to {port} @ {DEFAULT_BAUD} baud")
        except Exception as e:
            messagebox.showerror("Serial Error", f"Could not open {port}:\n{e}")
            self._log(f"Connect error: {e}")

    def _disconnect(self):
        self.stop_event.set()
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        if self.csv_file is not None:
            try:
                self.csv_file.close()
            except Exception:
                pass
            self.csv_file = None
            self.csv_writer = None
        self.conn_btn.config(text="Connect", bg="#0f5132")
        self.state_badge.config(text="DISCONNECTED", bg="#1f2937", fg=MUTED)
        self._log("Disconnected.")

    def _reader_loop(self):
        while not self.stop_event.is_set() and self.ser is not None:
            try:
                raw = self.ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line.startswith("{"):
                    continue
                data = json.loads(line)
                self.rx_queue.put(data)
            except (json.JSONDecodeError, ValueError):
                continue
            except Exception as e:
                self.rx_queue.put({"_err": str(e)})
                break

    def _send(self, cmd):
        if self.ser is None:
            self._log(f"Not connected (skipped: {cmd})")
            return
        try:
            with self.tx_lock:
                self.ser.write((cmd.strip() + "\n").encode("utf-8"))
                self.ser.flush()
            self._log(f"TX -> {cmd}")
        except Exception as e:
            self._log(f"TX error: {e}")

    def _send_limits(self):
        parts = [f"{k}={v.get().strip()}" for k, v in self.lim_vars.items() if v.get().strip()]
        self._send("LIM:" + ",".join(parts))

    def _send_ir(self):
        parts = [f"{k}={v.get().strip()}" for k, v in self.ir_vars.items() if v.get().strip()]
        self._send("IR:" + ",".join(parts))

    def _log_csv(self, d):
        if not self.logging_enabled.get():
            return
        try:
            if self.csv_writer is None:
                exists = os.path.exists(CSV_LOG_PATH) and os.path.getsize(CSV_LOG_PATH) > 0
                self.csv_file = open(CSV_LOG_PATH, "a", newline="", encoding="utf-8")
                self.csv_writer = csv.writer(self.csv_file)
                if not exists:
                    self.csv_writer.writerow(CSV_HEADER)
            ts = datetime.datetime.now().isoformat(timespec="seconds")
            self.csv_writer.writerow([
                ts, d.get("t", 0), d.get("state", ""), d.get("reason", ""),
                d.get("strikes", 0), d.get("rpm", 0), d.get("temp", 0),
                d.get("vib", 0), d.get("volt", 0), d.get("curr", 0),
                d.get("pwr", 0), d.get("pwm", 0), d.get("sd", False),
                d.get("sd_file", ""),
            ])
            self.csv_file.flush()
        except Exception as e:
            self._log(f"CSV log error: {e}")

    def _poll_queue(self):
        updated = False
        while True:
            try:
                item = self.rx_queue.get_nowait()
            except queue.Empty:
                break
            if "_err" in item:
                self._log(f"Serial drop: {item['_err']}")
                self._disconnect()
                break
            self._ingest(item)
            updated = True
        if updated:
            self._draw_plots()
        self.after(100, self._poll_queue)

    def _ingest(self, d):
        st = str(d.get("state", "UNKNOWN"))
        reason = str(d.get("reason", "NONE"))
        strikes = int(d.get("strikes", 0))

        badge_text = f"{st} — {reason} ({strikes}/3)" if reason != "NONE" else st
        if st == "FAULT":
            self.state_badge.config(text=badge_text, bg="#7f1d1d", fg="#fecdd3")
        elif st.startswith("WARN"):
            self.state_badge.config(text=badge_text, bg="#78350f", fg="#fde68a")
        elif st == "NORMAL":
            self.state_badge.config(text=badge_text, bg="#064e3b", fg="#a7f3d0")
        else:
            self.state_badge.config(text=badge_text, bg="#1e3a5f", fg=TEXT)

        self.kpi_labels["rpm"][0].config(text=f"{float(d.get('rpm', 0)):.0f} RPM")
        self.kpi_labels["temp"][0].config(text=f"{float(d.get('temp', 0)):.1f} °C")
        self.kpi_labels["vib"][0].config(text=f"{float(d.get('vib', 0)):.2f} g")
        self.kpi_labels["curr"][0].config(text=f"{float(d.get('curr', 0)):.0f} mA")
        self.kpi_labels["volt"][0].config(text=f"{float(d.get('volt', 0)):.2f} V")
        self.kpi_labels["pwr"][0].config(text=f"{float(d.get('pwr', 0)):.2f} W")

        for err in d.get("errs", []):
            self._log(f"HW: {err}")

        idx = 1 if not self.hist_t else self.hist_t[-1] + 1
        self.hist_t.append(idx)
        self.hist_rpm.append(float(d.get("rpm", 0)))
        self.hist_tmp.append(float(d.get("temp", 0)))
        self.hist_vib.append(float(d.get("vib", 0)))
        self.hist_curr.append(float(d.get("curr", 0)))
        self.hist_volt.append(float(d.get("volt", 0)))

        self._log_csv(d)

    def _style_ax(self, ax, title):
        ax.set_facecolor(SURFACE)
        ax.set_title(title, color=TEXT, fontsize=9, fontweight="bold", loc="left", pad=6)
        ax.grid(True, color=BORDER, linewidth=0.6, alpha=0.8)
        ax.tick_params(colors=MUTED, labelsize=8)
        for spine in ax.spines.values():
            spine.set_color(BORDER)

    def _rebuild_axes(self):
        self.fig.clear()
        self.axes = {}
        mode = self.view_mode.get()

        if mode == "2x2 Grid":
            gs = self.fig.add_gridspec(2, 2, hspace=0.42, wspace=0.25, left=0.07, right=0.95, top=0.92, bottom=0.09)
            self.axes["rpm"] = self.fig.add_subplot(gs[0, 0])
            self.axes["temp"] = self.fig.add_subplot(gs[0, 1])
            self.axes["vib"] = self.fig.add_subplot(gs[1, 0])
            self.axes["power"] = self.fig.add_subplot(gs[1, 1])
        elif mode == "Stacked":
            gs = self.fig.add_gridspec(4, 1, hspace=0.48, left=0.07, right=0.94, top=0.94, bottom=0.07)
            self.axes["rpm"] = self.fig.add_subplot(gs[0, 0])
            self.axes["temp"] = self.fig.add_subplot(gs[1, 0])
            self.axes["vib"] = self.fig.add_subplot(gs[2, 0])
            self.axes["power"] = self.fig.add_subplot(gs[3, 0])
        else:
            key = mode.lower()
            ax = self.fig.add_subplot(111)
            self.fig.subplots_adjust(left=0.08, right=0.93, top=0.90, bottom=0.11)
            self.axes[key] = ax

        self._draw_plots()

    def _parse_float(self, var, fallback):
        try:
            return float(var.get())
        except Exception:
            return fallback

    def _draw_plots(self):
        xs = list(range(-len(self.hist_t) + 1, 1)) if self.hist_t else []
        rmin = self._parse_float(self.lim_vars["rmin"], 200.0)
        rmax = self._parse_float(self.lim_vars["rmax"], 325.0)
        tmax = self._parse_float(self.lim_vars["temp"], 42.0)
        vmax = self._parse_float(self.lim_vars["vib"], 10.0)
        cmax = self._parse_float(self.lim_vars["curr"], 320.0)
        vmin = self._parse_float(self.lim_vars["volt"], 4.50)

        for key, ax in self.axes.items():
            ax.clear()
            if key == "rpm":
                self._style_ax(ax, "Optical Tachometer (RPM)")
                ax.axhspan(rmin, rmax, color=CYAN, alpha=0.09, label="Safe Band")
                ax.axhline(rmax, color=RED, linestyle="--", linewidth=0.9)
                if xs:
                    ax.plot(xs, list(self.hist_rpm), color=CYAN, linewidth=1.8)
                ax.set_ylim(0, max(380, rmax + 40, max(self.hist_rpm, default=0) + 25))
            elif key == "temp":
                self._style_ax(ax, "MPU6050 Die Temperature (°C)")
                ax.axhline(tmax, color=RED, linestyle="--", linewidth=0.9)
                if xs:
                    ax.plot(xs, list(self.hist_tmp), color=ORANGE, linewidth=1.8)
                hi = max(tmax + 5, max(self.hist_tmp, default=0) + 3)
                ax.set_ylim(18, hi)
            elif key == "vib":
                self._style_ax(ax, "Vibration Peak-to-Peak (g)")
                ax.axhline(vmax, color=RED, linestyle="--", linewidth=0.9)
                if xs:
                    ax.plot(xs, list(self.hist_vib), color=VIOLET, linewidth=1.8)
                ax.set_ylim(0, max(vmax + 2, max(self.hist_vib, default=0) + 1.5))
            elif key == "power":
                self._style_ax(ax, "Load Current (mA) & Bus Voltage (V)")
                ax.axhline(cmax, color=RED, linestyle="--", linewidth=0.9)
                if xs:
                    ax.plot(xs, list(self.hist_curr), color=GREEN, linewidth=1.8, label="mA")
                ax.set_ylim(0, max(cmax + 60, max(self.hist_curr, default=0) + 40))
                if xs:
                    ax2 = ax.twinx()
                    ax2.plot(xs, list(self.hist_volt), color=CYAN, linewidth=1.3, alpha=0.85, label="V")
                    ax2.axhline(vmin, color=AMBER, linestyle=":", linewidth=0.8)
                    ax2.set_ylim(0, max(7.5, max(self.hist_volt, default=0) + 1.0))
                    ax2.tick_params(colors=CYAN, labelsize=7)
                    for sp in ax2.spines.values():
                        sp.set_color(BORDER)

            if xs:
                ax.set_xlim(min(xs[0], -10), 1)
            else:
                ax.text(0.5, 0.5, "Waiting for live telemetry...", transform=ax.transAxes,
                        ha="center", va="center", color=MUTED, fontsize=9)

        self.canvas.draw_idle()

    def _save_snapshot(self):
        default_name = f"omni_guardian_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            initialfile=default_name,
            filetypes=[("PNG Image", "*.png")],
        )
        if path:
            self.fig.savefig(path, dpi=150, facecolor=BG)
            self._log(f"Saved snapshot: {path}")

    def _on_close(self):
        self._disconnect()
        self.destroy()


def main():
    app = OmniGuardianSCADA()
    app.mainloop()


if __name__ == "__main__":
    main()
