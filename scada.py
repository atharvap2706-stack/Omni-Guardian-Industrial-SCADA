# ==============================================================================
# OMNI-GUARDIAN v3.1 — HIGH-VISIBILITY INDUSTRIAL SCADA CONSOLE
# Platform: Linux Mint / Ubuntu / Windows (Python 3 + Tkinter + Matplotlib)
# Dependencies: pip install pyserial matplotlib
#
# UPGRADES FOR MAXIMUM GRAPH SIZE & CLARITY:
#   - Auto-maximizes window to fill screen (F11 for true fullscreen, Esc exits)
#   - Collapsible right sidebar (268px fixed) -> Hide for 100% full-width graphs
#   - Event log moved to bottom 1-line ticker + sidebar LOG tab (+120px taller!)
#   - Ultra-slim horizontal KPI strip + live readout values inside chart titles
#   - Multi-mode chart views: 2x2 GRID, STACKED oscilloscope, or click any graph
#     (or use RPM / TEMP / VIB / POWER buttons) to zoom that metric full-screen
#   - Shaded area fills, glowing leading-edge markers, Pause/Freeze frame, PNG save
#   - Linux Mint safe: USB/ACM port filter + DTR/RTS reset disabled on connect
# ==============================================================================

import csv
import json
import os
import queue
import threading
import time
from collections import deque
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox

import serial
import serial.tools.list_ports

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

# ==============================================================================
# INDUSTRIAL DARK THEME PALETTE
# ==============================================================================
BG_ROOT     = "#050811"
BG_PANEL    = "#0B1120"
BG_CARD     = "#111A2E"
BG_INPUT    = "#19243D"
BORDER_CLR  = "#1E2D4A"

TXT_MAIN    = "#F1F5F9"
TXT_SUB     = "#94A3B8"
TXT_DIM     = "#64748B"

CLR_CYAN    = "#00E5FF"   # Optical RPM
CLR_ORANGE  = "#FB923C"   # MPU6050 Die Temp
CLR_VIOLET  = "#C084FC"   # 3-Axis Vibration
CLR_EMERALD = "#34D399"   # Load Current / Nominal
CLR_SKY     = "#38BDF8"   # Bus Voltage
CLR_AMBER   = "#F59E0B"   # Warning
CLR_CRIMSON = "#F43F5E"   # Fault / Threshold

FONT_UI     = "DejaVu Sans"
FONT_MONO   = "DejaVu Sans Mono"

HIST_MAX    = 120         # 2-minute live sliding window @ 1 Hz
CSV_FILE    = "omni_guardian_telemetry.csv"
SIDEBAR_W   = 268


class OmniGuardianSCADA:
    def __init__(self, root):
        self.root = root
        self.root.title("OMNI-GUARDIAN // Industrial SCADA Telemetry Console")
        self.root.configure(bg=BG_ROOT)
        self.root.minsize(960, 560)
        self._maximize_window()

        # Serial & State
        self.ser = None
        self.serial_running = False
        self.rx_queue = queue.Queue()
        self.pkt_times = deque(maxlen=20)
        self.rx_blink = False
        self.fullscreen = False
        self.plot_paused = False
        self.sidebar_visible = True
        self.view_mode = "GRID"   # GRID | STACKED | RPM | TEMP | VIB | PWR
        self._title_fs = 9.5
        self._fills = []
        self._ax_to_mode = {}
        self.last_telem = {}

        # CSV Historian
        self.csv_rows = 0
        self._init_csv()

        # History Buffers
        self.t_idx = deque(maxlen=HIST_MAX)
        self.rpm_hist = deque(maxlen=HIST_MAX)
        self.rpm_avg = deque(maxlen=HIST_MAX)
        self.temp_hist = deque(maxlen=HIST_MAX)
        self.temp_avg = deque(maxlen=HIST_MAX)
        self.vib_hist = deque(maxlen=HIST_MAX)
        self.vib_avg = deque(maxlen=HIST_MAX)
        self.curr_hist = deque(maxlen=HIST_MAX)
        self.volt_hist = deque(maxlen=HIST_MAX)
        self.sample_counter = 0
        self.vib_peak = 0.0
        self.last_state = "DISCONNECTED"

        # Active Config (Synced from ESP32 on first packet)
        self.limits = {
            "RPM_MIN": 200.0,
            "RPM_MAX": 325.0,
            "TEMP_MAX": 42.0,
            "TEMP_OFF": 0.0,
            "VIB_MAX": 10.0,
            "CURR_MAX": 320.0,
            "VOLT_MIN": 4.50,
        }
        self.ir_cfg = {
            "DEBOUNCE": 15000,
            "SCALE": 3.25,
            "ALPHA": 0.30,
            "MEDIAN": 5,
            "TIMEOUT": 1500,
        }
        self.node_synced = False

        self._setup_styles()
        self._build_ui()
        self._refresh_ports()
        self._log_event("INFO", "SCADA ready. Select ESP32 port and click CONNECT. Click any graph to zoom.")

        # Keyboard shortcuts for carnival booth display
        self.root.bind("<F11>", self._toggle_fullscreen)
        self.root.bind("<Escape>", self._on_escape)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll_queue)

    def _maximize_window(self):
        try:
            self.root.attributes("-zoomed", True)
            return
        except Exception:
            pass
        try:
            self.root.state("zoomed")
            return
        except Exception:
            pass
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.root.geometry(f"{max(1024, sw - 10)}x{max(600, sh - 50)}+0+0")

    def _toggle_fullscreen(self, _event=None):
        self.fullscreen = not self.fullscreen
        try:
            self.root.attributes("-fullscreen", self.fullscreen)
        except Exception:
            pass

    def _on_escape(self, _event=None):
        if self.fullscreen:
            self.fullscreen = False
            try:
                self.root.attributes("-fullscreen", False)
            except Exception:
                pass
        elif self.view_mode != "GRID":
            self._set_view_mode("GRID")

    # --------------------------------------------------------------------------
    # DARK TTK STYLES
    # --------------------------------------------------------------------------
    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.TNotebook", background=BG_PANEL, borderwidth=0)
        style.configure(
            "Dark.TNotebook.Tab",
            background=BG_CARD,
            foreground=TXT_SUB,
            padding=(8, 5),
            font=(FONT_UI, 7, "bold"),
            borderwidth=0,
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", BG_INPUT)],
            foreground=[("selected", CLR_CYAN)],
        )
        style.configure(
            "Dark.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_CARD,
            foreground=TXT_MAIN,
            arrowcolor=CLR_CYAN,
            bordercolor=BORDER_CLR,
        )
        style.configure(
            "Dark.Horizontal.TScale",
            background=BG_PANEL,
            troughcolor=BG_INPUT,
            sliderthickness=12,
        )

    def _init_csv(self):
        if not os.path.exists(CSV_FILE):
            with open(CSV_FILE, "w", newline="") as f:
                csv.writer(f).writerow([
                    "timestamp", "node_uptime_s", "state", "strikes", "reason",
                    "rpm", "rpm_raw", "mpu_temp_c", "vib_g", "volt_v", "curr_ma", "power_w", "pwm_pct"
                ])

    # --------------------------------------------------------------------------
    # UI LAYOUT (ENGINEERED TO MAXIMIZE CHART PIXELS)
    # --------------------------------------------------------------------------
    def _build_ui(self):
        # 1. ULTRA-SLIM HEADER (42px)
        hdr = tk.Frame(self.root, bg=BG_PANEL, height=42, highlightbackground=BORDER_CLR, highlightthickness=1)
        hdr.pack(fill="x", padx=6, pady=(5, 3))
        hdr.pack_propagate(False)

        tk.Label(hdr, text="◆ OMNI-GUARDIAN", font=(FONT_UI, 11, "bold"), fg=CLR_CYAN, bg=BG_PANEL).pack(side="left", padx=(10, 8))

        self.lbl_state = tk.Label(
            hdr, text=" ● DISCONNECTED ", font=(FONT_MONO, 9, "bold"),
            fg=TXT_MAIN, bg="#334155", padx=7, pady=2
        )
        self.lbl_state.pack(side="left", padx=3)

        self.lbl_health = tk.Label(
            hdr, text="HP: --%", font=(FONT_MONO, 8, "bold"),
            fg=CLR_EMERALD, bg=BG_CARD, padx=7, pady=2,
            highlightbackground=BORDER_CLR, highlightthickness=1
        )
        self.lbl_health.pack(side="left", padx=3)

        self.lbl_strikes = tk.Label(
            hdr, text="STRIKES ○○○", font=(FONT_MONO, 8, "bold"),
            fg=TXT_SUB, bg=BG_CARD, padx=7, pady=2,
            highlightbackground=BORDER_CLR, highlightthickness=1
        )
        self.lbl_strikes.pack(side="left", padx=3)

        # Right Header Controls
        right_hdr = tk.Frame(hdr, bg=BG_PANEL)
        right_hdr.pack(side="right", padx=6)

        self.lbl_rx = tk.Label(right_hdr, text="● RX", font=(FONT_MONO, 8, "bold"), fg=TXT_DIM, bg=BG_PANEL)
        self.lbl_rx.pack(side="left", padx=(0, 4))
        self.lbl_hz = tk.Label(right_hdr, text="0.0Hz", font=(FONT_MONO, 8), fg=TXT_SUB, bg=BG_PANEL, width=5)
        self.lbl_hz.pack(side="left", padx=(0, 6))

        self.port_var = tk.StringVar()
        self.cmb_ports = ttk.Combobox(right_hdr, textvariable=self.port_var, width=13, state="readonly", style="Dark.TCombobox")
        self.cmb_ports.pack(side="left", padx=2)

        tk.Button(
            right_hdr, text="↻", command=self._refresh_ports, bg=BG_INPUT, fg=TXT_MAIN,
            bd=0, padx=6, pady=2, font=(FONT_UI, 8, "bold")
        ).pack(side="left", padx=2)

        self.btn_conn = tk.Button(
            right_hdr, text="CONNECT", command=self._toggle_connect, bg="#0284C7", fg="#FFFFFF",
            activebackground="#0369A1", bd=0, padx=9, pady=2, font=(FONT_UI, 8, "bold")
        )
        self.btn_conn.pack(side="left", padx=2)

        self.btn_panel_tog = tk.Button(
            right_hdr, text="PANEL ▶", command=self._toggle_sidebar, bg=BG_INPUT, fg=CLR_CYAN,
            bd=0, padx=7, pady=2, font=(FONT_MONO, 7, "bold")
        )
        self.btn_panel_tog.pack(side="left", padx=(6, 0))

        # 2. COMPACT SINGLE-ROW KPI RIBBON (~42px)
        kpi_bar = tk.Frame(self.root, bg=BG_ROOT)
        kpi_bar.pack(fill="x", padx=6, pady=(0, 3))
        for i in range(6):
            kpi_bar.columnconfigure(i, weight=1, uniform="kpi")

        self.kpi_rpm  = self._make_compact_kpi(kpi_bar, 0, "OPTICAL RPM", "0", "RPM", CLR_CYAN, "200–325")
        self.kpi_temp = self._make_compact_kpi(kpi_bar, 1, "MPU TEMP", "0.0", "°C", CLR_ORANGE, "MAX 42.0")
        self.kpi_vib  = self._make_compact_kpi(kpi_bar, 2, "VIBRATION", "0.00", "g", CLR_VIOLET, "PK 0.00g")
        self.kpi_curr = self._make_compact_kpi(kpi_bar, 3, "CURRENT", "0", "mA", CLR_EMERALD, "0.00 W")
        self.kpi_volt = self._make_compact_kpi(kpi_bar, 4, "BUS VOLT", "0.00", "V", CLR_SKY, "MIN 4.5V")
        self.kpi_node = self._make_compact_kpi(kpi_bar, 5, "PWM / BUF", "0%", "", TXT_MAIN, "SD -- 0s")

        # 3. MAIN WORKSPACE (MAXIMUM SPACE TO GRAPHS)
        self.body = tk.Frame(self.root, bg=BG_ROOT)
        self.body.pack(fill="both", expand=True, padx=6, pady=(0, 3))

        # Fixed-width sidebar packed right first so chart container absorbs ALL remaining width
        self.sidebar = tk.Frame(self.body, bg=BG_PANEL, width=SIDEBAR_W, highlightbackground=BORDER_CLR, highlightthickness=1)
        self.sidebar.pack(side="right", fill="y", padx=(5, 0))
        self.sidebar.pack_propagate(False)
        self._build_sidebar(self.sidebar)

        # Left Chart Area
        self.chart_wrap = tk.Frame(self.body, bg=BG_PANEL, highlightbackground=BORDER_CLR, highlightthickness=1)
        self.chart_wrap.pack(side="left", fill="both", expand=True)

        # Slim View-Mode Switcher Toolbar (28px)
        self._build_view_toolbar(self.chart_wrap)

        # Matplotlib Canvas Host (Takes ALL remaining vertical & horizontal space!)
        self.canvas_host = tk.Frame(self.chart_wrap, bg=BG_PANEL)
        self.canvas_host.pack(fill="both", expand=True, padx=1, pady=1)

        self.fig = Figure(figsize=(10.5, 6.0), dpi=100, facecolor=BG_PANEL)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.canvas_host)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.mpl_connect("button_press_event", self._on_chart_click)
        self._build_view_axes("GRID")

        # 4. ULTRA-SLIM 1-LINE EVENT TICKER AT BOTTOM (24px)
        ticker = tk.Frame(self.root, bg=BG_CARD, height=24, highlightbackground=BORDER_CLR, highlightthickness=1)
        ticker.pack(fill="x", padx=6, pady=(0, 5))
        ticker.pack_propagate(False)

        self.lbl_ticker = tk.Label(
            ticker, text="  [INFO] Initializing SCADA telemetry console...",
            font=(FONT_MONO, 7), fg=TXT_SUB, bg=BG_CARD, anchor="w"
        )
        self.lbl_ticker.pack(side="left", fill="x", expand=True, padx=4)

        tk.Label(
            ticker, text="F11: FULLSCREEN  •  ESC: GRID  •  CLICK GRAPH: ZOOM",
            font=(FONT_MONO, 7), fg=TXT_DIM, bg=BG_CARD
        ).pack(side="right", padx=8)

        tk.Button(
            ticker, text="OPEN LOG", command=self._open_log_tab,
            bg=BG_INPUT, fg=CLR_CYAN, bd=0, padx=7, pady=1, font=(FONT_MONO, 7, "bold")
        ).pack(side="right", padx=4, pady=2)

    def _make_compact_kpi(self, parent, col, title, init_val, unit, accent, subtext):
        card = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1)
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 4, 0))

        top_row = tk.Frame(card, bg=BG_CARD)
        top_row.pack(fill="x", padx=7, pady=(3, 0))

        left_meta = tk.Frame(top_row, bg=BG_CARD)
        left_meta.pack(side="left", anchor="w")
        tk.Label(left_meta, text=title, font=(FONT_UI, 6, "bold"), fg=TXT_SUB, bg=BG_CARD).pack(anchor="w")
        lbl_sub = tk.Label(left_meta, text=subtext, font=(FONT_MONO, 6), fg=TXT_DIM, bg=BG_CARD)
        lbl_sub.pack(anchor="w")

        val_box = tk.Frame(top_row, bg=BG_CARD)
        val_box.pack(side="right", anchor="e")
        lbl_val = tk.Label(val_box, text=init_val, font=(FONT_MONO, 14, "bold"), fg=accent, bg=BG_CARD)
        lbl_val.pack(side="left")
        if unit:
            tk.Label(val_box, text=unit, font=(FONT_MONO, 7, "bold"), fg=TXT_DIM, bg=BG_CARD).pack(side="left", padx=(2, 0), pady=(4, 0))

        bar_bg = tk.Canvas(card, height=3, bg=BG_INPUT, highlightthickness=0)
        bar_bg.pack(fill="x", padx=0, pady=(2, 0))
        bar_rect = bar_bg.create_rectangle(0, 0, 0, 3, fill=accent, width=0)

        return {"val": lbl_val, "sub": lbl_sub, "canvas": bar_bg, "bar": bar_rect, "accent": accent}

    def _update_kpi_bar(self, kpi, frac, color=None):
        c = kpi["canvas"]
        w = max(c.winfo_width(), 90)
        c.coords(kpi["bar"], 0, 0, int(max(0.0, min(1.0, frac)) * w), 3)
        c.itemconfig(kpi["bar"], fill=color or kpi["accent"])

    # --------------------------------------------------------------------------
    # VIEW MODE SWITCHER TOOLBAR
    # --------------------------------------------------------------------------
    def _build_view_toolbar(self, parent):
        bar = tk.Frame(parent, bg="#0F172A", height=28)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        tk.Label(bar, text=" VIEW:", font=(FONT_MONO, 7, "bold"), fg=TXT_DIM, bg="#0F172A").pack(side="left", padx=(6, 4))

        self.view_btns = {}
        modes = [
            ("GRID",    "2×2 GRID"),
            ("STACKED", "STACKED"),
            ("RPM",     "RPM"),
            ("TEMP",    "TEMP"),
            ("VIB",     "VIB"),
            ("PWR",     "POWER"),
        ]
        for key, label in modes:
            btn = tk.Button(
                bar, text=label, command=lambda m=key: self._set_view_mode(m),
                bg=BG_INPUT if key != "GRID" else "#0284C7",
                fg=TXT_SUB if key != "GRID" else "#FFFFFF",
                bd=0, padx=8, pady=2, font=(FONT_MONO, 7, "bold"),
                activebackground="#0369A1", activeforeground="#FFFFFF"
            )
            btn.pack(side="left", padx=2, pady=3)
            self.view_btns[key] = btn

        # Right side plot controls
        tk.Button(
            bar, text="PNG", command=self._save_snapshot,
            bg=BG_INPUT, fg=CLR_CYAN, bd=0, padx=7, pady=2, font=(FONT_MONO, 7, "bold")
        ).pack(side="right", padx=(2, 6), pady=3)

        tk.Button(
            bar, text="CLR", command=self._clear_charts,
            bg=BG_INPUT, fg=TXT_SUB, bd=0, padx=7, pady=2, font=(FONT_MONO, 7, "bold")
        ).pack(side="right", padx=2, pady=3)

        self.btn_pause = tk.Button(
            bar, text="PAUSE", command=self._toggle_pause,
            bg=BG_INPUT, fg=CLR_AMBER, bd=0, padx=8, pady=2, font=(FONT_MONO, 7, "bold")
        )
        self.btn_pause.pack(side="right", padx=2, pady=3)

        tk.Button(
            bar, text="FULL (F11)", command=self._toggle_fullscreen,
            bg=BG_INPUT, fg=TXT_MAIN, bd=0, padx=7, pady=2, font=(FONT_MONO, 7, "bold")
        ).pack(side="right", padx=2, pady=3)

    def _set_view_mode(self, mode):
        if mode not in ("GRID", "STACKED", "RPM", "TEMP", "VIB", "PWR"):
            return
        self.view_mode = mode
        for key, btn in self.view_btns.items():
            if key == mode:
                btn.config(bg="#0284C7", fg="#FFFFFF")
            else:
                btn.config(bg=BG_INPUT, fg=TXT_SUB)
        self._build_view_axes(mode)
        self._redraw_charts()

    def _toggle_sidebar(self):
        self.sidebar_visible = not self.sidebar_visible
        if self.sidebar_visible:
            self.sidebar.pack(side="right", fill="y", padx=(5, 0), before=self.chart_wrap)
            self.btn_panel_tog.config(text="PANEL ▶")
        else:
            self.sidebar.pack_forget()
            self.btn_panel_tog.config(text="◀ PANEL")
        self.canvas.draw_idle()

    def _toggle_pause(self):
        self.plot_paused = not self.plot_paused
        if self.plot_paused:
            self.btn_pause.config(text="RESUME", bg="#D97706", fg="#FFFFFF")
            self._log_event("INFO", "Chart display paused (CSV logging continues).")
        else:
            self.btn_pause.config(text="PAUSE", bg=BG_INPUT, fg=CLR_AMBER)
            self._redraw_charts()
            self._log_event("INFO", "Chart display resumed.")

    def _clear_charts(self):
        for dq in (self.t_idx, self.rpm_hist, self.rpm_avg, self.temp_hist, self.temp_avg,
                   self.vib_hist, self.vib_avg, self.curr_hist, self.volt_hist):
            dq.clear()
        self.sample_counter = 0
        self.vib_peak = 0.0
        self._clear_fills()
        self._build_view_axes(self.view_mode)
        self.canvas.draw_idle()
        self._log_event("INFO", "Chart history cleared.")

    def _on_chart_click(self, event):
        if event.inaxes is None:
            return
        clicked_mode = self._ax_to_mode.get(event.inaxes)
        if not clicked_mode:
            return
        if self.view_mode in ("GRID", "STACKED"):
            self._set_view_mode(clicked_mode)
        else:
            self._set_view_mode("GRID")

    # --------------------------------------------------------------------------
    # MULTI-MODE MATPLOTLIB CHART BUILDER (LARGE, TIGHT, HIGH-CONTRAST)
    # --------------------------------------------------------------------------
    def _clear_fills(self):
        for col in self._fills:
            try:
                col.remove()
            except Exception:
                pass
        self._fills = []

    def _build_view_axes(self, mode):
        self._clear_fills()
        self.fig.clear()
        self._ax_to_mode = {}

        # Reset references
        self.ax_rpm = self.ax_temp = self.ax_vib = self.ax_pwr = self.ax_volt = None
        self.line_rpm = self.line_rpm_avg = self.dot_rpm = None
        self.line_temp = self.line_temp_avg = self.dot_temp = None
        self.line_vib = self.line_vib_avg = self.dot_vib = None
        self.line_curr = self.line_volt = self.dot_curr = None
        self.th_rpm_min = self.th_rpm_max = self.th_temp_max = self.th_vib_max = self.th_curr_max = None

        if mode == "GRID":
            self.fig.subplots_adjust(left=0.056, right=0.946, top=0.928, bottom=0.068, wspace=0.16, hspace=0.25)
            self.ax_rpm  = self.fig.add_subplot(2, 2, 1)
            self.ax_temp = self.fig.add_subplot(2, 2, 2)
            self.ax_vib  = self.fig.add_subplot(2, 2, 3)
            self.ax_pwr  = self.fig.add_subplot(2, 2, 4)
            self.ax_volt = self.ax_pwr.twinx()
            title_fs, tick_fs, lw_main = 9.5, 8, 2.0

        elif mode == "STACKED":
            self.fig.subplots_adjust(left=0.060, right=0.946, top=0.942, bottom=0.052, hspace=0.30)
            self.ax_rpm  = self.fig.add_subplot(4, 1, 1)
            self.ax_temp = self.fig.add_subplot(4, 1, 2, sharex=self.ax_rpm)
            self.ax_vib  = self.fig.add_subplot(4, 1, 3, sharex=self.ax_rpm)
            self.ax_pwr  = self.fig.add_subplot(4, 1, 4, sharex=self.ax_rpm)
            self.ax_volt = self.ax_pwr.twinx()
            title_fs, tick_fs, lw_main = 8.5, 7.5, 1.9

        else:
            # FULL-SCREEN FOCUS MODE FOR ONE SELECTED METRIC
            self.fig.subplots_adjust(left=0.062, right=0.942 if mode == "PWR" else 0.978, top=0.908, bottom=0.088)
            ax = self.fig.add_subplot(1, 1, 1)
            if mode == "RPM":
                self.ax_rpm = ax
            elif mode == "TEMP":
                self.ax_temp = ax
            elif mode == "VIB":
                self.ax_vib = ax
            elif mode == "PWR":
                self.ax_pwr = ax
                self.ax_volt = ax.twinx()
            title_fs, tick_fs, lw_main = 12, 9, 2.6

        self._title_fs = title_fs

        if self.ax_rpm is not None:
            self._style_axis(self.ax_rpm, "OPTICAL TACHOMETER (RPM)", "RPM", CLR_CYAN, title_fs, tick_fs)
            (self.line_rpm,)     = self.ax_rpm.plot([], [], color=CLR_CYAN, lw=lw_main, zorder=3, label="Live RPM")
            (self.line_rpm_avg,) = self.ax_rpm.plot([], [], color="#FFFFFF", lw=1.1, ls="--", alpha=0.65, zorder=4, label="5s Avg")
            (self.dot_rpm,)      = self.ax_rpm.plot([], [], marker="o", color=CLR_CYAN, ms=6, mec="#FFFFFF", mew=0.8, zorder=5)
            self.th_rpm_min = self.ax_rpm.axhline(self.limits["RPM_MIN"], color=CLR_AMBER, ls=":", lw=1.25, zorder=2)
            self.th_rpm_max = self.ax_rpm.axhline(self.limits["RPM_MAX"], color=CLR_CRIMSON, ls=":", lw=1.25, zorder=2)
            self.ax_rpm.set_ylim(0, 400)
            self.ax_rpm.legend(loc="upper left", fontsize=7 if mode != "RPM" else 8.5, facecolor=BG_CARD, edgecolor=BORDER_CLR, labelcolor=TXT_MAIN, framealpha=0.85)
            self._ax_to_mode[self.ax_rpm] = "RPM"

        if self.ax_temp is not None:
            self._style_axis(self.ax_temp, "MPU6050 DIE TEMPERATURE (°C)", "°C", CLR_ORANGE, title_fs, tick_fs)
            (self.line_temp,)     = self.ax_temp.plot([], [], color=CLR_ORANGE, lw=lw_main, zorder=3, label="MPU Temp")
            (self.line_temp_avg,) = self.ax_temp.plot([], [], color="#FFFFFF", lw=1.1, ls="--", alpha=0.65, zorder=4, label="5s Avg")
            (self.dot_temp,)      = self.ax_temp.plot([], [], marker="o", color=CLR_ORANGE, ms=6, mec="#FFFFFF", mew=0.8, zorder=5)
            self.th_temp_max = self.ax_temp.axhline(self.limits["TEMP_MAX"], color=CLR_CRIMSON, ls=":", lw=1.25, zorder=2)
            self.ax_temp.set_ylim(18, 55)
            self.ax_temp.legend(loc="upper left", fontsize=7 if mode != "TEMP" else 8.5, facecolor=BG_CARD, edgecolor=BORDER_CLR, labelcolor=TXT_MAIN, framealpha=0.85)
            self._ax_to_mode[self.ax_temp] = "TEMP"

        if self.ax_vib is not None:
            self._style_axis(self.ax_vib, "3-AXIS VIBRATION (g)", "g", CLR_VIOLET, title_fs, tick_fs)
            (self.line_vib,)     = self.ax_vib.plot([], [], color=CLR_VIOLET, lw=lw_main, zorder=3, label="Peak-Peak g")
            (self.line_vib_avg,) = self.ax_vib.plot([], [], color="#FFFFFF", lw=1.1, ls="--", alpha=0.65, zorder=4, label="5s Avg")
            (self.dot_vib,)      = self.ax_vib.plot([], [], marker="o", color=CLR_VIOLET, ms=6, mec="#FFFFFF", mew=0.8, zorder=5)
            self.th_vib_max = self.ax_vib.axhline(self.limits["VIB_MAX"], color=CLR_CRIMSON, ls=":", lw=1.25, zorder=2)
            self.ax_vib.set_ylim(0, 14)
            self.ax_vib.legend(loc="upper left", fontsize=7 if mode != "VIB" else 8.5, facecolor=BG_CARD, edgecolor=BORDER_CLR, labelcolor=TXT_MAIN, framealpha=0.85)
            self._ax_to_mode[self.ax_vib] = "VIB"

        if self.ax_pwr is not None:
            self._style_axis(self.ax_pwr, "ELECTRICAL LOAD (mA) & BUS (V)", "mA", CLR_EMERALD, title_fs, tick_fs)
            self.ax_volt.set_ylabel("V", color=CLR_SKY, fontsize=tick_fs, fontweight="bold")
            self.ax_volt.tick_params(axis="y", colors=CLR_SKY, labelsize=tick_fs)
            for sp in self.ax_volt.spines.values():
                sp.set_color(BORDER_CLR)
            (self.line_curr,) = self.ax_pwr.plot([], [], color=CLR_EMERALD, lw=lw_main, zorder=3, label="Current (mA)")
            (self.dot_curr,)  = self.ax_pwr.plot([], [], marker="o", color=CLR_EMERALD, ms=6, mec="#FFFFFF", mew=0.8, zorder=5)
            (self.line_volt,) = self.ax_volt.plot([], [], color=CLR_SKY, lw=max(1.4, lw_main * 0.75), ls="--", zorder=3, label="Bus (V)")
            self.th_curr_max = self.ax_pwr.axhline(self.limits["CURR_MAX"], color=CLR_CRIMSON, ls=":", lw=1.25, zorder=2)
            self.ax_pwr.set_ylim(0, 400)
            self.ax_volt.set_ylim(0, 8)
            h1, l1 = self.ax_pwr.get_legend_handles_labels()
            h2, l2 = self.ax_volt.get_legend_handles_labels()
            self.ax_pwr.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=7 if mode != "PWR" else 8.5, facecolor=BG_CARD, edgecolor=BORDER_CLR, labelcolor=TXT_MAIN, framealpha=0.85)
            self._ax_to_mode[self.ax_pwr] = "PWR"
            self._ax_to_mode[self.ax_volt] = "PWR"

        if mode == "STACKED":
            for ax in (self.ax_rpm, self.ax_temp, self.ax_vib):
                ax.tick_params(labelbottom=False)

        self.canvas.draw_idle()

    def _style_axis(self, ax, title, ylabel, accent, title_fs, tick_fs):
        ax.set_facecolor("#080D18")
        ax.set_title(title, color=accent, fontsize=title_fs, fontweight="bold", loc="left", pad=5)
        ax.set_ylabel(ylabel, color=TXT_SUB, fontsize=tick_fs, fontweight="bold")
        ax.tick_params(colors=TXT_DIM, labelsize=tick_fs)
        ax.grid(True, color="#172238", linestyle="--", linewidth=0.65)
        for sp in ax.spines.values():
            sp.set_color(BORDER_CLR)

    # --------------------------------------------------------------------------
    # RIGHT SIDEBAR (4 COMPACT TABS INCLUDING FULL EVENT LOG)
    # --------------------------------------------------------------------------
    def _build_sidebar(self, parent):
        self.nb = ttk.Notebook(parent, style="Dark.TNotebook")
        self.nb.pack(fill="both", expand=True, padx=3, pady=3)

        tab_ctrl = tk.Frame(self.nb, bg=BG_PANEL)
        tab_ir   = tk.Frame(self.nb, bg=BG_PANEL)
        tab_lim  = tk.Frame(self.nb, bg=BG_PANEL)
        tab_log  = tk.Frame(self.nb, bg=BG_PANEL)

        self.nb.add(tab_ctrl, text="CTRL")
        self.nb.add(tab_ir,   text="IR")
        self.nb.add(tab_lim,  text="LIMITS")
        self.nb.add(tab_log,  text="LOG")

        self._build_tab_control(tab_ctrl)
        self._build_tab_ir_tuner(tab_ir)
        self._build_tab_limits(tab_lim)
        self._build_tab_log(tab_log)

    def _open_log_tab(self):
        if not self.sidebar_visible:
            self._toggle_sidebar()
        self.nb.select(3)

    def _build_tab_control(self, parent):
        sec1 = self._section_box(parent, "ACTUATION  (OUT3 / OUT4)")
        row = tk.Frame(sec1, bg=BG_CARD)
        row.pack(fill="x", padx=7, pady=(0, 4))
        row.columnconfigure((0, 1), weight=1)
        tk.Button(row, text="▶ START", command=lambda: self._send_cmd("START"), bg="#059669", fg="#FFF", bd=0, pady=8, font=(FONT_UI, 8, "bold")).grid(row=0, column=0, sticky="ew", padx=(0, 3))
        tk.Button(row, text="■ STOP", command=lambda: self._send_cmd("STOP"), bg="#D97706", fg="#FFF", bd=0, pady=8, font=(FONT_UI, 8, "bold")).grid(row=0, column=1, sticky="ew", padx=(3, 0))
        tk.Button(sec1, text="↺ RESET FAULT / SILENCE", command=lambda: self._send_cmd("RESET"), bg="#E11D48", fg="#FFF", bd=0, pady=7, font=(FONT_UI, 8, "bold")).pack(fill="x", padx=7, pady=(0, 7))

        sec2 = self._section_box(parent, "PWM THROTTLE")
        self.pwm_var = tk.IntVar(value=85)
        self.lbl_pwm_set = tk.Label(sec2, text="Duty Cycle: 85%", font=(FONT_MONO, 9, "bold"), fg=CLR_CYAN, bg=BG_CARD)
        self.lbl_pwm_set.pack(anchor="w", padx=7)
        ttk.Scale(
            sec2, from_=0, to=100, variable=self.pwm_var, orient="horizontal", style="Dark.Horizontal.TScale",
            command=lambda v: self.lbl_pwm_set.config(text=f"Duty Cycle: {int(float(v))}%")
        ).pack(fill="x", padx=7, pady=3)
        pr = tk.Frame(sec2, bg=BG_CARD)
        pr.pack(fill="x", padx=7, pady=(2, 4))
        for pct in (50, 70, 85, 100):
            tk.Button(pr, text=f"{pct}%", command=lambda p=pct: self._set_pwm(p), bg=BG_INPUT, fg=TXT_MAIN, bd=0, pady=4, font=(FONT_MONO, 7, "bold")).pack(side="left", expand=True, fill="x", padx=2)
        tk.Button(sec2, text="APPLY PWM", command=lambda: self._set_pwm(self.pwm_var.get()), bg="#0284C7", fg="#FFF", bd=0, pady=6, font=(FONT_UI, 8, "bold")).pack(fill="x", padx=7, pady=(0, 7))

        sec3 = self._section_box(parent, "HISTORIAN & NODE STATUS")
        self.lbl_csv_stat = tk.Label(sec3, text="CSV: 0 rows logged", font=(FONT_MONO, 7), fg=CLR_EMERALD, bg=BG_CARD)
        self.lbl_csv_stat.pack(anchor="w", padx=7, pady=(0, 3))
        self.lbl_hw_diag = tk.Label(sec3, text="MPU: -- | INA: -- | SD: --", font=(FONT_MONO, 7), fg=TXT_SUB, bg=BG_CARD)
        self.lbl_hw_diag.pack(anchor="w", padx=7, pady=(0, 6))
        db = tk.Frame(sec3, bg=BG_CARD)
        db.pack(fill="x", padx=7, pady=(0, 7))
        tk.Button(db, text="SAVE PNG", command=self._save_snapshot, bg=BG_INPUT, fg=CLR_CYAN, bd=0, pady=5, font=(FONT_UI, 7, "bold")).pack(side="left", expand=True, fill="x", padx=(0, 2))
        tk.Button(db, text="RST PEAK", command=self._reset_vib_peak, bg=BG_INPUT, fg=TXT_MAIN, bd=0, pady=5, font=(FONT_UI, 7, "bold")).pack(side="left", expand=True, fill="x", padx=(2, 0))

    def _build_tab_ir_tuner(self, parent):
        sec = self._section_box(parent, "IR TACHOMETER TUNER")
        self.lbl_ir_echo = tk.Label(sec, text="Waiting for node telemetry...", font=(FONT_MONO, 7), fg=CLR_CYAN, bg=BG_CARD, justify="left", wraplength=235)
        self.lbl_ir_echo.pack(anchor="w", padx=7, pady=(0, 4))

        self.var_ir_debounce = tk.IntVar(value=15000)
        self.var_ir_scale    = tk.DoubleVar(value=3.25)
        self.var_ir_alpha    = tk.DoubleVar(value=0.30)
        self.var_ir_timeout  = tk.IntVar(value=1500)
        self.var_ir_median   = tk.IntVar(value=5)

        self._add_param_slider(sec, "Debounce (µs)", self.var_ir_debounce, 3000, 40000, 500, "{:.0f}")
        self._add_param_slider(sec, "Pulse Scale", self.var_ir_scale, 1.0, 10.0, 0.05, "{:.2f}")
        self._add_param_slider(sec, "EMA Alpha", self.var_ir_alpha, 0.05, 1.0, 0.05, "{:.2f}")
        self._add_param_slider(sec, "Timeout (ms)", self.var_ir_timeout, 500, 4000, 100, "{:.0f}")

        r_row = tk.Frame(sec, bg=BG_CARD)
        r_row.pack(fill="x", padx=7, pady=(2, 4))
        tk.Label(r_row, text="Med:", font=(FONT_UI, 7, "bold"), fg=TXT_SUB, bg=BG_CARD).pack(side="left")
        for m in (1, 3, 5, 7):
            tk.Radiobutton(
                r_row, text=f"{m}x", variable=self.var_ir_median, value=m,
                bg=BG_CARD, fg=TXT_MAIN, selectcolor=BG_INPUT, font=(FONT_MONO, 7, "bold")
            ).pack(side="left", expand=True)

        tk.Button(sec, text="APPLY IR SETTINGS", command=self._apply_ir_settings, bg="#059669", fg="#FFF", bd=0, pady=7, font=(FONT_UI, 8, "bold")).pack(fill="x", padx=7, pady=(4, 3))
        tk.Button(sec, text="RESET DEFAULTS", command=self._reset_ir_defaults, bg=BG_INPUT, fg=TXT_SUB, bd=0, pady=5, font=(FONT_UI, 7, "bold")).pack(fill="x", padx=7, pady=(0, 7))

        tk.Label(
            parent,
            text="TIPS:\n• Double-count/jitter -> raise Debounce\n  (18k–25k µs) or Median = 5x/7x.\n• Too high/low -> adjust Pulse Scale.",
            font=(FONT_MONO, 7), fg=TXT_DIM, bg=BG_PANEL, justify="left"
        ).pack(anchor="w", padx=7, pady=6)

    def _build_tab_limits(self, parent):
        sec = self._section_box(parent, "SAFETY ENVELOPE & CAL")
        self.var_rpm_min  = tk.DoubleVar(value=200.0)
        self.var_rpm_max  = tk.DoubleVar(value=325.0)
        self.var_temp_max = tk.DoubleVar(value=42.0)
        self.var_temp_off = tk.DoubleVar(value=0.0)
        self.var_vib_max  = tk.DoubleVar(value=10.0)
        self.var_curr_max = tk.DoubleVar(value=320.0)
        self.var_volt_min = tk.DoubleVar(value=4.50)

        self._add_param_slider(sec, "Min RPM", self.var_rpm_min, 50, 350, 5, "{:.0f}")
        self._add_param_slider(sec, "Max RPM", self.var_rpm_max, 150, 600, 5, "{:.0f}")
        self._add_param_slider(sec, "Max Temp (°C)", self.var_temp_max, 25, 75, 0.5, "{:.1f}")
        self._add_param_slider(sec, "MPU Temp Off (°C)", self.var_temp_off, -20.0, 15.0, 0.5, "{:+.1f}")
        self._add_param_slider(sec, "Max Vib (g)", self.var_vib_max, 2.0, 25.0, 0.5, "{:.1f}")
        self._add_param_slider(sec, "Max Curr (mA)", self.var_curr_max, 100, 800, 10, "{:.0f}")
        self._add_param_slider(sec, "Min Volt (V)", self.var_volt_min, 3.0, 6.0, 0.1, "{:.2f}")

        tk.Button(sec, text="SYNC LIMITS", command=self._apply_limits, bg="#0284C7", fg="#FFF", bd=0, pady=7, font=(FONT_UI, 8, "bold")).pack(fill="x", padx=7, pady=(5, 3))
        tk.Button(sec, text="RESET DEFAULTS", command=self._reset_limit_defaults, bg=BG_INPUT, fg=TXT_SUB, bd=0, pady=5, font=(FONT_UI, 7, "bold")).pack(fill="x", padx=7, pady=(0, 7))

    def _build_tab_log(self, parent):
        top = tk.Frame(parent, bg=BG_CARD, height=24)
        top.pack(fill="x", padx=4, pady=(4, 0))
        tk.Label(top, text=" EVENT & ALARM STREAM", font=(FONT_MONO, 7, "bold"), fg=CLR_CYAN, bg=BG_CARD).pack(side="left", pady=3)
        tk.Button(top, text="CLEAR", command=self._clear_log, bg=BG_INPUT, fg=TXT_SUB, bd=0, font=(FONT_MONO, 7, "bold"), padx=6).pack(side="right", padx=4, pady=2)

        self.txt_log = tk.Text(parent, bg="#080C16", fg=TXT_MAIN, font=(FONT_MONO, 7), bd=0, state="disabled", wrap="word", padx=6, pady=4)
        self.txt_log.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.txt_log.tag_config("INFO", foreground=TXT_SUB)
        self.txt_log.tag_config("OK", foreground=CLR_EMERALD)
        self.txt_log.tag_config("WARN", foreground=CLR_AMBER)
        self.txt_log.tag_config("FAULT", foreground=CLR_CRIMSON)
        self.txt_log.tag_config("CMD", foreground=CLR_CYAN)

    def _log_event(self, level, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] [{level:<5}] {msg}"
        if hasattr(self, "txt_log"):
            self.txt_log.config(state="normal")
            self.txt_log.insert("end", line + "\n", level)
            self.txt_log.see("end")
            self.txt_log.config(state="disabled")
        if hasattr(self, "lbl_ticker"):
            clr_map = {"INFO": TXT_SUB, "OK": CLR_EMERALD, "WARN": CLR_AMBER, "FAULT": CLR_CRIMSON, "CMD": CLR_CYAN}
            self.lbl_ticker.config(text="  " + line, fg=clr_map.get(level, TXT_SUB))

    def _clear_log(self):
        self.txt_log.config(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.config(state="disabled")

    def _section_box(self, parent, title):
        box = tk.Frame(parent, bg=BG_CARD, highlightbackground=BORDER_CLR, highlightthickness=1)
        box.pack(fill="x", padx=4, pady=(4, 2))
        tk.Label(box, text=title, font=(FONT_UI, 7, "bold"), fg=CLR_CYAN, bg=BG_CARD).pack(anchor="w", padx=7, pady=(6, 3))
        return box

    def _add_param_slider(self, parent, label, var, lo, hi, step, fmt):
        row = tk.Frame(parent, bg=BG_CARD)
        row.pack(fill="x", padx=7, pady=(1, 0))
        tk.Label(row, text=label, font=(FONT_UI, 7), fg=TXT_SUB, bg=BG_CARD).pack(side="left")
        lbl_v = tk.Label(row, text=fmt.format(var.get()), font=(FONT_MONO, 7, "bold"), fg=TXT_MAIN, bg=BG_CARD)
        lbl_v.pack(side="right")

        def _on_move(val):
            snapped = round(float(val) / step) * step
            var.set(int(snapped) if isinstance(var, tk.IntVar) else round(snapped, 3))
            lbl_v.config(text=fmt.format(var.get()))

        ttk.Scale(parent, from_=lo, to=hi, variable=var, orient="horizontal", style="Dark.Horizontal.TScale", command=_on_move).pack(fill="x", padx=7, pady=(0, 2))
        var._readout_lbl = lbl_v
        var._fmt = fmt

    def _sync_slider_labels(self):
        for v in (
            self.var_ir_debounce, self.var_ir_scale, self.var_ir_alpha, self.var_ir_timeout,
            self.var_rpm_min, self.var_rpm_max, self.var_temp_max, self.var_temp_off,
            self.var_vib_max, self.var_curr_max, self.var_volt_min,
        ):
            if hasattr(v, "_readout_lbl"):
                v._readout_lbl.config(text=v._fmt.format(v.get()))

    # --------------------------------------------------------------------------
    # SERIAL CONNECTION (LINUX MINT SAFE)
    # --------------------------------------------------------------------------
    def _refresh_ports(self):
        all_ports = list(serial.tools.list_ports.comports())
        usb_ports = [p for p in all_ports if any(k in p.device.upper() for k in ("TTYUSB", "TTYACM", "COM"))]
        chosen = usb_ports if usb_ports else all_ports
        names = [p.device for p in chosen]
        self.cmb_ports["values"] = names
        if chosen:
            preferred = names[0]
            for p in chosen:
                desc = (p.description or "").upper()
                if any(k in desc for k in ("CP210", "CH340", "CH341", "UART", "USB", "SILABS")):
                    preferred = p.device
                    break
            self.port_var.set(preferred)
        else:
            self.port_var.set("")

    def _toggle_connect(self):
        if self.serial_running:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning("No Port", "No ESP32 port found. Plug in USB and click ↻.")
            return
        try:
            self.ser = serial.Serial()
            self.ser.port = port
            self.ser.baudrate = 115200
            self.ser.timeout = 0.5
            self.ser.dtr = False
            self.ser.rts = False
            self.ser.open()
            self.serial_running = True
            self.node_synced = False
            self.btn_conn.config(text="DISCONNECT", bg="#E11D48")
            self._log_event("OK", f"Connected {port} @ 115200 (DTR/RTS off). Waiting for JSON...")
            threading.Thread(target=self._serial_reader, daemon=True).start()
        except Exception as e:
            messagebox.showerror("Connection Error", f"Could not open {port}:\n{e}")

    def _disconnect(self):
        self.serial_running = False
        try:
            if self.ser and self.ser.is_open:
                self.ser.close()
        except Exception:
            pass
        self.ser = None
        self.btn_conn.config(text="CONNECT", bg="#0284C7")
        self.lbl_state.config(text=" ● DISCONNECTED ", bg="#334155")
        self.lbl_rx.config(fg=TXT_DIM)
        self._log_event("INFO", "Serial link closed.")

    def _serial_reader(self):
        while self.serial_running and self.ser:
            try:
                raw = self.ser.readline()
                if not raw:
                    continue
                line = raw.decode("utf-8", "ignore").strip()
                s = line.find("{")
                e = line.rfind("}")
                if s != -1 and e > s:
                    self.rx_queue.put(json.loads(line[s:e + 1]))
            except Exception:
                if not self.serial_running:
                    break
                time.sleep(0.05)

    def _send_cmd(self, cmd):
        if not (self.ser and self.ser.is_open):
            self._log_event("WARN", f"'{cmd}' skipped — not connected.")
            return
        try:
            self.ser.write((cmd.strip() + "\n").encode("utf-8"))
            self._log_event("CMD", f"TX -> {cmd}")
        except Exception as e:
            self._log_event("FAULT", f"TX error: {e}")

    def _set_pwm(self, val):
        self.pwm_var.set(int(val))
        self.lbl_pwm_set.config(text=f"Duty Cycle: {int(val)}%")
        self._send_cmd(f"PWM:{int(val)}")

    def _apply_ir_settings(self):
        for c in (
            f"IR:DEBOUNCE={self.var_ir_debounce.get()}",
            f"IR:SCALE={self.var_ir_scale.get():.2f}",
            f"IR:ALPHA={self.var_ir_alpha.get():.2f}",
            f"IR:MEDIAN={self.var_ir_median.get()}",
            f"IR:TIMEOUT={self.var_ir_timeout.get()}",
        ):
            self._send_cmd(c)
            time.sleep(0.03)
        self._log_event("OK", "IR settings sent to ESP32.")

    def _reset_ir_defaults(self):
        self.var_ir_debounce.set(15000)
        self.var_ir_scale.set(3.25)
        self.var_ir_alpha.set(0.30)
        self.var_ir_median.set(5)
        self.var_ir_timeout.set(1500)
        self._sync_slider_labels()
        self._apply_ir_settings()

    def _apply_limits(self):
        updates = {
            "RPM_MIN": self.var_rpm_min.get(),
            "RPM_MAX": self.var_rpm_max.get(),
            "TEMP_MAX": self.var_temp_max.get(),
            "TEMP_OFF": self.var_temp_off.get(),
            "VIB_MAX": self.var_vib_max.get(),
            "CURR_MAX": self.var_curr_max.get(),
            "VOLT_MIN": self.var_volt_min.get(),
        }
        self.limits.update(updates)
        for k, v in updates.items():
            self._send_cmd(f"LIM:{k}={v}")
            time.sleep(0.03)
        self._update_chart_thresholds()
        self._log_event("OK", "Safety limits synced to ESP32 & charts.")

    def _reset_limit_defaults(self):
        self.var_rpm_min.set(200.0)
        self.var_rpm_max.set(325.0)
        self.var_temp_max.set(42.0)
        self.var_temp_off.set(0.0)
        self.var_vib_max.set(10.0)
        self.var_curr_max.set(320.0)
        self.var_volt_min.set(4.50)
        self._sync_slider_labels()
        self._apply_limits()

    def _update_chart_thresholds(self):
        if self.th_rpm_min is not None:
            self.th_rpm_min.set_ydata([self.limits["RPM_MIN"], self.limits["RPM_MIN"]])
        if self.th_rpm_max is not None:
            self.th_rpm_max.set_ydata([self.limits["RPM_MAX"], self.limits["RPM_MAX"]])
        if self.th_temp_max is not None:
            self.th_temp_max.set_ydata([self.limits["TEMP_MAX"], self.limits["TEMP_MAX"]])
        if self.th_vib_max is not None:
            self.th_vib_max.set_ydata([self.limits["VIB_MAX"], self.limits["VIB_MAX"]])
        if self.th_curr_max is not None:
            self.th_curr_max.set_ydata([self.limits["CURR_MAX"], self.limits["CURR_MAX"]])
        self.canvas.draw_idle()

    def _save_snapshot(self):
        fname = f"omni_scada_snapshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        self.fig.savefig(fname, dpi=160, facecolor=BG_PANEL)
        self._log_event("OK", f"Saved snapshot -> {fname}")

    def _reset_vib_peak(self):
        self.vib_peak = 0.0
        self._log_event("INFO", "Peak vibration hold cleared.")

    # --------------------------------------------------------------------------
    # REAL-TIME TELEMETRY INGESTION & REDRAW
    # --------------------------------------------------------------------------
    def _poll_queue(self):
        updated = False
        while not self.rx_queue.empty():
            self._handle_packet(self.rx_queue.get_nowait())
            updated = True
        if updated and not self.plot_paused:
            self._redraw_charts()
        self.root.after(100, self._poll_queue)

    def _handle_packet(self, d):
        self.last_telem = d
        now = time.time()
        self.pkt_times.append(now)
        if len(self.pkt_times) >= 2:
            dt = self.pkt_times[-1] - self.pkt_times[0]
            self.lbl_hz.config(text=f"{(len(self.pkt_times)-1)/dt:.1f}Hz" if dt > 0 else "0.0Hz")

        self.rx_blink = not self.rx_blink
        self.lbl_rx.config(fg=CLR_EMERALD if self.rx_blink else "#065F46")

        state   = str(d.get("state", "STOPPED"))
        strikes = int(d.get("strikes", 0))
        reason  = str(d.get("reason", "NONE"))
        rpm     = float(d.get("rpm", 0.0))
        rpm_raw = float(d.get("rpm_raw", rpm))
        temp    = float(d.get("temp", 0.0))
        vib     = float(d.get("vib", 0.0))
        volt    = float(d.get("volt", 0.0))
        curr    = float(d.get("curr", 0.0))
        power   = float(d.get("power", round((volt * curr) / 1000.0, 2)))
        pwm     = int(d.get("pwm", 0))
        sd_ok   = bool(d.get("sd", False))
        buf_s   = int(d.get("buf", 0))
        dumps   = int(d.get("dumps", 0))

        if vib > self.vib_peak:
            self.vib_peak = vib

        if not self.node_synced:
            node_lim = d.get("limits", {})
            node_ir  = d.get("ir_cfg", {})
            if node_lim:
                self.limits.update(node_lim)
                self.var_rpm_min.set(self.limits.get("RPM_MIN", 200.0))
                self.var_rpm_max.set(self.limits.get("RPM_MAX", 325.0))
                self.var_temp_max.set(self.limits.get("TEMP_MAX", 42.0))
                self.var_temp_off.set(self.limits.get("TEMP_OFF", 0.0))
                self.var_vib_max.set(self.limits.get("VIB_MAX", 10.0))
                self.var_curr_max.set(self.limits.get("CURR_MAX", 320.0))
                self.var_volt_min.set(self.limits.get("VOLT_MIN", 4.50))
            if node_ir:
                self.ir_cfg.update(node_ir)
                self.var_ir_debounce.set(int(self.ir_cfg.get("DEBOUNCE", 15000)))
                self.var_ir_scale.set(float(self.ir_cfg.get("SCALE", 3.25)))
                self.var_ir_alpha.set(float(self.ir_cfg.get("ALPHA", 0.30)))
                self.var_ir_median.set(int(self.ir_cfg.get("MEDIAN", 5)))
                self.var_ir_timeout.set(int(self.ir_cfg.get("TIMEOUT", 1500)))
            self._sync_slider_labels()
            self._update_chart_thresholds()
            self.node_synced = True

        if "ir_cfg" in d:
            ic = d["ir_cfg"]
            self.lbl_ir_echo.config(
                text=f"Deb={ic.get('DEBOUNCE')}µs Scale={ic.get('SCALE')} α={ic.get('ALPHA')} Med={ic.get('MEDIAN')}x TO={ic.get('TIMEOUT')}ms"
            )

        if state != self.last_state:
            if state == "FAULT":
                self._log_event("FAULT", f"3-STRIKE FAULT ({reason}) — Cutoff & SD dump triggered!")
            elif state == "WARN":
                self._log_event("WARN", f"Anomaly ({reason}) — Strike {strikes}/3")
            elif state == "NORMAL":
                self._log_event("OK", "Operating envelope nominal.")
            elif state == "STOPPED":
                self._log_event("INFO", "Standby (STOPPED).")
            self.last_state = state

        st_colors = {
            "NORMAL":  ("#059669", " ● NORMAL "),
            "WARN":    ("#D97706", f" ▲ WARN {strikes}/3 {reason} "),
            "FAULT":   ("#E11D48", f" ✖ FAULT: {reason} "),
            "STOPPED": ("#334155", " ■ STOPPED "),
        }
        bg_c, txt_s = st_colors.get(state, ("#334155", f" ● {state} "))
        self.lbl_state.config(text=txt_s, bg=bg_c)

        s_dots = "".join("●" if i < strikes else "○" for i in range(3))
        self.lbl_strikes.config(text=f"STRIKES {s_dots}", fg=CLR_CRIMSON if strikes >= 3 else (CLR_AMBER if strikes > 0 else TXT_SUB))

        health = 0 if state == "FAULT" else max(
            5, min(100,
                   100
                   - int(max(0, (temp / max(1, self.limits["TEMP_MAX"]) - 0.70) * 100))
                   - int(max(0, (vib / max(1, self.limits["VIB_MAX"]) - 0.50) * 80))
                   - strikes * 20)
        )
        self.lbl_health.config(text=f"HP: {health}%", fg=CLR_EMERALD if health >= 75 else (CLR_AMBER if health >= 40 else CLR_CRIMSON))

        # Compact KPI updates
        self.kpi_rpm["val"].config(text=f"{rpm:.0f}")
        self.kpi_rpm["sub"].config(text=f"{self.limits['RPM_MIN']:.0f}–{self.limits['RPM_MAX']:.0f} | r:{rpm_raw:.0f}")
        self._update_kpi_bar(self.kpi_rpm, rpm / max(400.0, self.limits["RPM_MAX"] * 1.2), CLR_CYAN if (self.limits["RPM_MIN"] <= rpm <= self.limits["RPM_MAX"] or state == "STOPPED") else CLR_CRIMSON)

        self.kpi_temp["val"].config(text=f"{temp:.1f}")
        self.kpi_temp["sub"].config(text=f"MAX {self.limits['TEMP_MAX']:.1f}°C")
        self._update_kpi_bar(self.kpi_temp, temp / max(50.0, self.limits["TEMP_MAX"] * 1.2), CLR_ORANGE if temp <= self.limits["TEMP_MAX"] else CLR_CRIMSON)

        self.kpi_vib["val"].config(text=f"{vib:.2f}")
        self.kpi_vib["sub"].config(text=f"PK {self.vib_peak:.2f}g")
        self._update_kpi_bar(self.kpi_vib, vib / max(10.0, self.limits["VIB_MAX"]), CLR_VIOLET if vib <= self.limits["VIB_MAX"] else CLR_CRIMSON)

        self.kpi_curr["val"].config(text=f"{curr:.0f}")
        self.kpi_curr["sub"].config(text=f"{power:.2f}W / {self.limits['CURR_MAX']:.0f}")
        self._update_kpi_bar(self.kpi_curr, curr / max(320.0, self.limits["CURR_MAX"]), CLR_EMERALD if curr <= self.limits["CURR_MAX"] else CLR_CRIMSON)

        self.kpi_volt["val"].config(text=f"{volt:.2f}")
        self.kpi_volt["sub"].config(text=f"MIN {self.limits['VOLT_MIN']:.2f}V")
        self._update_kpi_bar(self.kpi_volt, volt / 7.5, CLR_SKY if (volt >= self.limits["VOLT_MIN"] or volt < 0.5) else CLR_CRIMSON)

        self.kpi_node["val"].config(text=f"{pwm}%")
        self.kpi_node["sub"].config(text=f"SD:{'OK' if sd_ok else 'NO'} {buf_s}s ({dumps})")
        self._update_kpi_bar(self.kpi_node, buf_s / 180.0, CLR_EMERALD if sd_ok else CLR_AMBER)

        self.lbl_hw_diag.config(text=f"MPU:{'OK' if d.get('mpu') else 'ERR'} | INA:{'OK' if d.get('ina') else 'ERR'} | SD:{'OK' if sd_ok else 'NO'}")

        # History & Rolling Averages
        self.sample_counter += 1
        self.t_idx.append(self.sample_counter)
        self.rpm_hist.append(rpm)
        self.temp_hist.append(temp)
        self.vib_hist.append(vib)
        self.curr_hist.append(curr)
        self.volt_hist.append(volt)
        self.rpm_avg.append(sum(list(self.rpm_hist)[-5:]) / min(5, len(self.rpm_hist)))
        self.temp_avg.append(sum(list(self.temp_hist)[-5:]) / min(5, len(self.temp_hist)))
        self.vib_avg.append(sum(list(self.vib_hist)[-5:]) / min(5, len(self.vib_hist)))

        try:
            with open(CSV_FILE, "a", newline="") as f:
                csv.writer(f).writerow([
                    datetime.now().isoformat(timespec="seconds"),
                    d.get("ts", 0), state, strikes, reason,
                    rpm, rpm_raw, temp, vib, volt, curr, power, pwm
                ])
            self.csv_rows += 1
            self.lbl_csv_stat.config(text=f"CSV: {self.csv_rows} rows logged")
        except Exception:
            pass

    def _redraw_charts(self):
        x = list(self.t_idx)
        if not x:
            return
        self._clear_fills()

        xmin = max(0, x[-1] - HIST_MAX)
        xmax = max(HIST_MAX, x[-1] + 2) if len(x) < HIST_MAX else x[-1] + 2
        if len(x) >= HIST_MAX:
            xmin = x[0]

        tfs = self._title_fs

        if self.ax_rpm is not None:
            y = list(self.rpm_hist)
            self.line_rpm.set_data(x, y)
            self.line_rpm_avg.set_data(x, list(self.rpm_avg))
            self.dot_rpm.set_data([x[-1]], [y[-1]])
            self.ax_rpm.set_xlim(xmin, xmax)
            self.ax_rpm.set_ylim(0, max(400, max(y) * 1.15, self.limits["RPM_MAX"] * 1.15))
            self.ax_rpm.set_title(f"OPTICAL TACHOMETER   •   {y[-1]:.0f} RPM", color=CLR_CYAN, fontsize=tfs, loc="left", fontweight="bold", pad=5)
            if len(x) >= 2:
                self._fills.append(self.ax_rpm.fill_between(x, 0, y, color=CLR_CYAN, alpha=0.12, zorder=1))

        if self.ax_temp is not None:
            y = list(self.temp_hist)
            self.line_temp.set_data(x, y)
            self.line_temp_avg.set_data(x, list(self.temp_avg))
            self.dot_temp.set_data([x[-1]], [y[-1]])
            self.ax_temp.set_xlim(xmin, xmax)
            ylo = min(18, min(y) - 4)
            yhi = max(50, max(y) + 6, self.limits["TEMP_MAX"] + 6)
            self.ax_temp.set_ylim(ylo, yhi)
            self.ax_temp.set_title(f"MPU6050 DIE TEMP   •   {y[-1]:.1f} °C", color=CLR_ORANGE, fontsize=tfs, loc="left", fontweight="bold", pad=5)
            if len(x) >= 2:
                self._fills.append(self.ax_temp.fill_between(x, ylo, y, color=CLR_ORANGE, alpha=0.12, zorder=1))

        if self.ax_vib is not None:
            y = list(self.vib_hist)
            self.line_vib.set_data(x, y)
            self.line_vib_avg.set_data(x, list(self.vib_avg))
            self.dot_vib.set_data([x[-1]], [y[-1]])
            self.ax_vib.set_xlim(xmin, xmax)
            self.ax_vib.set_ylim(0, max(12, max(y) * 1.25, self.limits["VIB_MAX"] * 1.2))
            self.ax_vib.set_title(f"3-AXIS VIBRATION   •   {y[-1]:.2f} g  (PK {self.vib_peak:.2f}g)", color=CLR_VIOLET, fontsize=tfs, loc="left", fontweight="bold", pad=5)
            if len(x) >= 2:
                self._fills.append(self.ax_vib.fill_between(x, 0, y, color=CLR_VIOLET, alpha=0.13, zorder=1))

        if self.ax_pwr is not None:
            yc = list(self.curr_hist)
            yv = list(self.volt_hist)
            self.line_curr.set_data(x, yc)
            self.line_volt.set_data(x, yv)
            self.dot_curr.set_data([x[-1]], [yc[-1]])
            self.ax_pwr.set_xlim(xmin, xmax)
            self.ax_pwr.set_ylim(0, max(380, max(yc) * 1.2, self.limits["CURR_MAX"] * 1.15))
            self.ax_volt.set_ylim(0, max(8.0, max(yv) + 1.5))
            self.ax_pwr.set_title(f"LOAD & BUS   •   {yc[-1]:.0f} mA  /  {yv[-1]:.2f} V", color=CLR_EMERALD, fontsize=tfs, loc="left", fontweight="bold", pad=5)
            if len(x) >= 2:
                self._fills.append(self.ax_pwr.fill_between(x, 0, yc, color=CLR_EMERALD, alpha=0.12, zorder=1))

        self.canvas.draw_idle()

    def _on_close(self):
        self._disconnect()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = OmniGuardianSCADA(root)
    root.mainloop()
