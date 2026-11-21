"""Settings window (tkinter), on-screen toasts and the tray icon."""
import math
import os
import sys
import threading
import tkinter as tk
import winreg
from tkinter import ttk

import pystray
from PIL import Image, ImageDraw

from .config import ACTIONS, APP_DIR, BUTTON_LABELS

ACTION_LABEL = dict(ACTIONS)
LABEL_ACTION = {v: k for k, v in ACTIONS}
ACCENT = "#e4572e"
BG = "#1d1f24"
PANEL = "#272a31"
FG = "#e8e8ea"
MUTED = "#8b8f99"

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    main = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "kreomouse_app.pyw"))
    return f'"{pyw}" "{main}" --tray'


def set_run_at_startup(on: bool):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "KreoMouse", 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(k, "KreoMouse")
            except FileNotFoundError:
                pass


def tray_image(enabled: bool, size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = (228, 87, 46, 255) if enabled else (120, 124, 132, 255)
    # controller silhouette
    d.rounded_rectangle((4, 18, 60, 50), radius=14, fill=col)
    d.ellipse((6, 30, 26, 58), fill=col)
    d.ellipse((38, 30, 58, 58), fill=col)
    d.ellipse((14, 26, 24, 36), fill=(255, 255, 255, 255))      # stick
    d.rounded_rectangle((36, 26, 50, 34), radius=3, fill=(255, 255, 255, 230))  # trackpad
    return img


class Toast:
    def __init__(self, root):
        self.root = root
        self.win = None
        self.job = None

    def show(self, text, ms=1300):
        if self.win is None:
            w = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            w.attributes("-alpha", 0.92)
            w.configure(bg=BG)
            self.label = tk.Label(w, bg=BG, fg=FG, font=("Segoe UI Semibold", 13), padx=22, pady=10)
            self.label.pack()
            self.win = w
        self.label.configure(text=text)
        self.win.deiconify()
        self.win.update_idletasks()
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        ww, wh = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        self.win.geometry(f"+{(sw - ww) // 2}+{int(sh * 0.86) - wh}")
        self.win.lift()
        if self.job:
            self.root.after_cancel(self.job)
        self.job = self.root.after(ms, self.win.withdraw)


class App:
    def __init__(self, cfg, engine, start_hidden=False):
        self.cfg = cfg
        self.engine = engine
        self.root = tk.Tk()
        self.root.title("KreoMouse")
        # tk fonts follow Windows display scaling, so scale our pixel sizes the same way
        self.f = f = max(1.0, float(self.root.tk.call("tk", "scaling")) / (96 / 72))
        self.root.geometry(f"{int(1080 * f)}x{int(720 * f)}")
        self.root.minsize(int(960 * f), int(640 * f))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.toast = Toast(self.root)
        self.bound = []          # (refresh_fn) to re-read widgets from config
        self.hidden_hint_shown = False
        self._style()
        self._build()
        self.tray = None
        self._start_tray()
        if start_hidden:
            self.root.withdraw()
        self.root.after(30, self._tick)

    # ------------------------------------------------------------------ style
    def _style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, font=("Segoe UI", 10))
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Panel.TLabel", background=PANEL, foreground=FG)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        s.configure("Head.TLabel", background=BG, foreground=FG, font=("Segoe UI Semibold", 16))
        s.configure("Sec.TLabel", background=PANEL, foreground=ACCENT, font=("Segoe UI Semibold", 11))
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(16, 7))
        s.map("TNotebook.Tab", background=[("selected", BG)], foreground=[("selected", FG)])
        s.configure("TCheckbutton", background=PANEL, foreground=FG)
        s.map("TCheckbutton", background=[("active", PANEL)])
        s.configure("TRadiobutton", background=PANEL, foreground=FG)
        s.map("TRadiobutton", background=[("active", PANEL)])
        s.configure("Horizontal.TScale", background=PANEL, troughcolor="#3a3e47")
        s.configure("TButton", background="#3a3e47", foreground=FG, padding=(12, 5), borderwidth=0)
        s.map("TButton", background=[("active", "#4a4f5a")])
        s.configure("Accent.TButton", background=ACCENT, foreground="white")
        s.map("Accent.TButton", background=[("active", "#f06a43")])
        s.configure("TCombobox", fieldbackground=PANEL, background="#3a3e47", foreground=FG,
                    arrowcolor=FG, selectbackground=PANEL, selectforeground=FG)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)

    # ------------------------------------------------------------------ helpers
    def _get(self, path):
        d = self.cfg.data
        for p in path[:-1]:
            d = d[p]
        return d[path[-1]]

    def _set(self, path, value):
        d = self.cfg.data
        for p in path[:-1]:
            d = d[p]
        d[path[-1]] = value
        self.cfg.save()

    def section(self, parent, title):
        f = ttk.Frame(parent, style="Panel.TFrame", padding=(14, 10))
        f.pack(fill="x", pady=(0, 10))
        ttk.Label(f, text=title, style="Sec.TLabel").pack(anchor="w", pady=(0, 6))
        return f

    def slider(self, parent, path, label, lo, hi, step, fmt="{:.2f}", hint=""):
        row = ttk.Frame(parent, style="Panel.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, style="Panel.TLabel", width=22).pack(side="left")
        var = tk.DoubleVar(value=self._get(path))
        val = ttk.Label(row, text=fmt.format(var.get()), style="Panel.TLabel", width=8)

        def changed(_=None):
            v = round(round(var.get() / step) * step, 6)
            if isinstance(self._get(path), int) and float(step).is_integer():
                v = int(v)
            val.configure(text=fmt.format(v))
            self._set(path, v)

        sc = ttk.Scale(row, from_=lo, to=hi, variable=var, command=changed)
        sc.pack(side="left", fill="x", expand=True, padx=(4, 8))
        val.pack(side="left")
        if hint:
            ttk.Label(parent, text=hint, style="Muted.TLabel").pack(anchor="w", padx=(0, 0))

        def refresh():
            var.set(self._get(path))
            val.configure(text=fmt.format(self._get(path)))
        self.bound.append(refresh)

    def check(self, parent, path, label):
        var = tk.BooleanVar(value=self._get(path))
        cb = ttk.Checkbutton(parent, text=label, variable=var, command=lambda: self._set(path, var.get()))
        cb.pack(anchor="w", pady=2)
        self.bound.append(lambda: var.set(self._get(path)))
        return var

    def radios(self, parent, path, label, options):
        row = ttk.Frame(parent, style="Panel.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, style="Panel.TLabel", width=22).pack(side="left")
        var = tk.StringVar(value=self._get(path))
        for value, text in options:
            ttk.Radiobutton(row, text=text, value=value, variable=var,
                            command=lambda: self._set(path, var.get())).pack(side="left", padx=(0, 12))
        self.bound.append(lambda: var.set(self._get(path)))

    def scroll_area(self, nb, title):
        outer = ttk.Frame(nb)
        nb.add(outer, text=title)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(12, 12))
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def wheel(e):
            if str(nb.select()) == str(outer):
                canvas.yview_scroll(int(-e.delta / 120), "units")
        self.root.bind_all("<MouseWheel>", wheel, add="+")
        return inner

    # ------------------------------------------------------------------ layout
    def _build(self):
        top = ttk.Frame(self.root, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        ttk.Label(top, text="KreoMouse", style="Head.TLabel").pack(side="left")
        self.status = ttk.Label(top, text="Looking for controller…", foreground=MUTED)
        self.status.pack(side="left", padx=16)
        self.toggle_btn = ttk.Button(top, style="Accent.TButton", command=self._toggle_enabled)
        self.toggle_btn.pack(side="right")
        self.speed_lbl = ttk.Label(top, foreground=MUTED)
        self.speed_lbl.pack(side="right", padx=12)

        body = ttk.Frame(self.root, padding=(16, 4, 16, 12))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(body)
        right.pack(side="right", fill="y", padx=(14, 0))

        self.nb = ttk.Notebook(left)
        self.nb.pack(fill="both", expand=True)
        self._tab_cursor()
        self._tab_scroll()
        self._tab_trackpad()
        self._tab_buttons()
        self._tab_general()
        self._preview(right)

    def _tab_cursor(self):
        p = self.scroll_area(self.nb, "Cursor")
        s = self.section(p, "Sticks")
        roles = [("cursor", "Cursor"), ("scroll", "Scroll"), ("none", "Off")]
        self.radios(s, ("left_stick",), "Left stick", roles)
        self.radios(s, ("right_stick",), "Right stick", roles)
        self.radios(s, ("stick_style",), "Cursor stick style",
                    [("joystick", "Joystick"), ("trackpad", "Trackpad")])
        ttk.Label(s, text="Trackpad style: push the stick to drag the cursor like a finger; letting it spring "
                          "back doesn't move it. L3 switches styles.", style="Muted.TLabel",
                  wraplength=int(600 * self.f)).pack(anchor="w")

        s = self.section(p, "Speed")
        self.slider(s, ("sensitivity",), "Overall sensitivity", 0.25, 4.0, 0.05, "{:.2f}x",
                    "D-pad up/down changes this from the controller.")
        self.slider(s, ("stick", "max_speed"), "Max speed (px/s)", 200, 5000, 50, "{:.0f}")
        self.slider(s, ("precision_factor",), "Precision mode speed", 0.05, 1.0, 0.05, "{:.2f}x")

        s = self.section(p, "Joystick tracking")
        self.slider(s, ("stick", "deadzone"), "Inner deadzone", 0.0, 0.4, 0.01, "{:.0%}",
                    "Raise this if the cursor drifts when you're not touching the stick.")
        self.slider(s, ("stick", "outer_deadzone"), "Outer deadzone", 0.6, 1.0, 0.01, "{:.0%}")
        self.slider(s, ("stick", "curve"), "Response curve", 1.0, 4.0, 0.1, "{:.1f}",
                    "1 = linear. Higher = finer control near the centre, fast at the edge.")
        self.slider(s, ("stick", "accel_boost"), "Full-tilt boost", 1.0, 4.0, 0.1, "{:.1f}x")
        self.slider(s, ("stick", "accel_delay_ms"), "Boost after (ms)", 0, 1500, 10, "{:.0f}")
        self.slider(s, ("stick", "accel_ramp_ms"), "Boost ramp (ms)", 0, 2000, 10, "{:.0f}")
        self.slider(s, ("stick", "smoothing"), "Smoothing", 0.0, 1.0, 0.05, "{:.2f}")
        self.check(s, ("stick", "invert_x"), "Invert X")
        self.check(s, ("stick", "invert_y"), "Invert Y")

        s = self.section(p, "Stick as trackpad")
        self.slider(s, ("stick_trackpad", "range_px"), "Swipe distance (px)", 50, 1500, 10, "{:.0f}",
                    "How far the cursor moves for one centre-to-edge push.")
        self.check(s, ("stick_trackpad", "edge_glide"), "Keep gliding while held at the edge")
        self.slider(s, ("stick_trackpad", "edge_speed"), "Edge glide speed", 100, 3000, 50, "{:.0f}")

        s = self.section(p, "Output")
        self.radios(s, ("move_method",), "Cursor movement",
                    [("relative", "Standard"), ("exact", "Exact pixels")])
        ttk.Label(s, text="Exact pixels ignores Windows' 'Enhance pointer precision', so the speed matches the "
                          "sliders exactly.", style="Muted.TLabel", wraplength=int(600 * self.f)).pack(anchor="w")

    def _tab_scroll(self):
        p = self.scroll_area(self.nb, "Scroll")
        s = self.section(p, "Stick scrolling")
        self.slider(s, ("scroll", "speed"), "Speed (notches/s)", 1, 60, 1, "{:.0f}")
        self.slider(s, ("scroll", "curve"), "Response curve", 1.0, 4.0, 0.1, "{:.1f}")
        self.slider(s, ("scroll", "deadzone"), "Deadzone", 0.0, 0.5, 0.01, "{:.0%}")
        self.check(s, ("scroll", "smooth"), "Smooth scrolling (small steps)")
        self.check(s, ("scroll", "horizontal"), "Allow sideways scrolling")
        self.check(s, ("scroll", "invert"), "Invert direction")

    def _tab_trackpad(self):
        p = self.scroll_area(self.nb, "Trackpad")
        s = self.section(p, "Controller trackpad")
        ttk.Label(s, text="The trackpad is only sent in D mode (PlayStation-style). In X mode Windows can't see "
                          "it, so switch the controller to D mode to use it. If Steam is open, turn off "
                          "'PlayStation Configuration Support' so Steam doesn't grab the controller.",
                  style="Muted.TLabel", wraplength=int(600 * self.f)).pack(anchor="w", pady=(0, 6))
        self.check(s, ("trackpad", "enabled"), "Use trackpad")
        self.slider(s, ("trackpad", "sensitivity"), "Sensitivity", 0.2, 4.0, 0.05, "{:.2f}x")
        self.slider(s, ("trackpad", "accel"), "Acceleration", 0.0, 3.0, 0.05, "{:.2f}")
        s = self.section(p, "Gestures")
        self.check(s, ("trackpad", "tap_to_click"), "Tap to click (2-finger tap = right click)")
        self.slider(s, ("trackpad", "tap_ms"), "Max tap time (ms)", 60, 400, 10, "{:.0f}")
        self.slider(s, ("trackpad", "tap_move"), "Max tap movement", 0.005, 0.1, 0.005, "{:.3f}")
        self.check(s, ("trackpad", "two_finger_scroll"), "Two-finger scroll")
        self.slider(s, ("trackpad", "scroll_speed"), "Scroll speed", 0.2, 4.0, 0.05, "{:.2f}x")
        self.check(s, ("trackpad", "natural_scroll"), "Natural scrolling (content follows fingers)")
        self.check(s, ("trackpad", "right_click_zone"), "Press right half of pad = right click")
        s = self.section(p, "Edge scrolling (one finger)")
        ttk.Label(s, text="Put one finger on the right edge of the pad and slide up/down to scroll, like a "
                          "scrollbar. Useful because the Mirage's pad may only track one finger.",
                  style="Muted.TLabel", wraplength=int(600 * self.f)).pack(anchor="w", pady=(0, 6))
        self.check(s, ("trackpad", "edge_scroll"), "Scroll with the right edge")
        self.check(s, ("trackpad", "edge_scroll_horizontal"), "Scroll sideways with the bottom edge")
        self.slider(s, ("trackpad", "edge_width"), "Edge strip width", 0.05, 0.3, 0.01, "{:.0%}")
        self.slider(s, ("trackpad", "edge_scroll_speed"), "Edge scroll speed", 0.2, 4.0, 0.05, "{:.2f}x")
        self.check(s, ("trackpad", "edge_scroll_invert"), "Reverse edge scroll direction")

    def _tab_buttons(self):
        p = self.scroll_area(self.nb, "Buttons")
        s = self.section(p, "Button mapping")
        ttk.Label(s, text="Pick an action, or type your own key combo like  key:ctrl+shift+t  or  key:f5",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 6))
        labels = [lbl for _, lbl in ACTIONS]
        grid = ttk.Frame(s, style="Panel.TFrame")
        grid.pack(fill="x")
        for r, (btn, text) in enumerate(BUTTON_LABELS.items()):
            ttk.Label(grid, text=text, style="Panel.TLabel", width=26).grid(row=r, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=ACTION_LABEL.get(self.cfg["buttons"].get(btn, "none"),
                                                      self.cfg["buttons"].get(btn, "none")))
            cb = ttk.Combobox(grid, textvariable=var, values=labels, width=34)
            cb.grid(row=r, column=1, sticky="w", pady=2)

            def commit(_=None, b=btn, v=var):
                txt = v.get().strip()
                code = LABEL_ACTION.get(txt, txt if (txt.startswith("key:") or txt in ACTION_LABEL) else None)
                if code is None:
                    v.set(ACTION_LABEL.get(self.cfg["buttons"][b], self.cfg["buttons"][b]))
                    return
                self.cfg["buttons"][b] = code
                self.cfg.save()
            cb.bind("<<ComboboxSelected>>", commit)
            cb.bind("<Return>", commit)
            cb.bind("<FocusOut>", commit)
            self.bound.append(lambda b=btn, v=var: v.set(ACTION_LABEL.get(self.cfg["buttons"][b],
                                                                          self.cfg["buttons"][b])))
        s = self.section(p, "Triggers & mouse-mode switch")
        self.slider(s, ("triggers", "press"), "Trigger press point", 0.05, 0.95, 0.01, "{:.0%}")
        self.slider(s, ("triggers", "release"), "Trigger release point", 0.02, 0.9, 0.01, "{:.0%}")
        self.slider(s, ("toggle_combo_ms",), "Back+Start hold (ms)", 300, 3000, 50, "{:.0f}",
                    "Hold Back + Start this long to turn mouse mode on/off (Home button works too).")

    def _tab_general(self):
        p = self.scroll_area(self.nb, "General")
        s = self.section(p, "App")
        self.check(s, ("rumble",), "Rumble when mouse mode turns on/off")
        self.check(s, ("show_toasts",), "Show on-screen messages")
        var = tk.BooleanVar(value=self.cfg["run_at_startup"])

        def startup():
            try:
                set_run_at_startup(var.get())
                self._set(("run_at_startup",), var.get())
            except OSError as e:
                var.set(not var.get())
                self.toast.show(f"Couldn't change startup: {e}")
        ttk.Checkbutton(s, text="Start with Windows (in the tray)", variable=var, command=startup).pack(anchor="w")
        self.slider(s, ("poll_hz",), "Update rate (Hz)", 60, 1000, 10, "{:.0f}")
        row = ttk.Frame(s, style="Panel.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Open settings folder", command=lambda: os.startfile(APP_DIR)).pack(side="left")
        ttk.Button(row, text="Reset everything to defaults", command=self._reset).pack(side="left", padx=8)

        s = self.section(p, "Controller info")
        self.info_lbl = ttk.Label(s, text="", style="Panel.TLabel", justify="left", font=("Consolas", 9))
        self.info_lbl.pack(anchor="w")
        ttk.Label(s, text="Live raw report (useful if the trackpad isn't detected):", style="Muted.TLabel").pack(
            anchor="w", pady=(6, 0))
        self.raw_lbl = ttk.Label(s, text="", style="Panel.TLabel", justify="left", font=("Consolas", 9),
                                 wraplength=int(620 * self.f))
        self.raw_lbl.pack(anchor="w")
        row = ttk.Frame(s, style="Panel.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Force D-mode device (VID:PID)", style="Panel.TLabel").pack(side="left")
        ov = tk.StringVar(value=self.cfg["hid_override"])
        e = ttk.Entry(row, textvariable=ov, width=12)
        e.pack(side="left", padx=8)
        e.bind("<FocusOut>", lambda _e: self._set(("hid_override",), ov.get().strip()))

    def _preview(self, parent):
        box = ttk.Frame(parent, style="Panel.TFrame", padding=12)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="Live view", style="Sec.TLabel").pack(anchor="w")
        self.cv = tk.Canvas(box, width=int(290 * self.f), height=int(560 * self.f), bg=PANEL, highlightthickness=0)
        self.cv.pack(fill="both", expand=True, pady=(6, 0))

    # ------------------------------------------------------------------ live
    def _draw_stick(self, cx, cy, r, x, y, dz, outer, label, role):
        cv = self.cv
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#4a4f5a", width=2)
        cv.create_oval(cx - r * outer, cy - r * outer, cx + r * outer, cy + r * outer, outline="#3a3e47", dash=(3, 3))
        cv.create_oval(cx - r * dz, cy - r * dz, cx + r * dz, cy + r * dz, fill="#3a3e47", outline="")
        px, py = cx + x * r, cy - y * r
        active = math.hypot(x, y) > dz
        cv.create_line(cx, cy, px, py, fill=ACCENT if active else MUTED)
        k = 7 * self.f
        cv.create_oval(px - k, py - k, px + k, py + k, fill=ACCENT if active else MUTED, outline="")
        cv.create_text(cx, cy + r + 14 * self.f, text=f"{label} · {role}", fill=MUTED, font=("Segoe UI", 9))

    def _redraw(self, v):
        cv = self.cv
        cv.delete("all")
        s = v.get("state")
        w = max(240, cv.winfo_width())
        st = self.cfg["stick"]
        lx = ly = rx = ry = lt = rt = 0.0
        touches, buttons, has_tp = [], set(), False
        if s is not None and s.connected:
            lx, ly, rx, ry, lt, rt = s.lx, s.ly, s.rx, s.ry, s.lt, s.rt
            touches, buttons, has_tp = s.touches, s.buttons, s.has_touchpad
        F = self.f
        r = 52 * F
        self._draw_stick(w * 0.27, 70 * F, r, lx, ly, st["deadzone"], st["outer_deadzone"], "Left",
                         self.cfg["left_stick"])
        self._draw_stick(w * 0.73, 70 * F, r, rx, ry, st["deadzone"], st["outer_deadzone"], "Right",
                         self.cfg["right_stick"])
        # triggers
        y0 = 160 * F
        for i, (name, val) in enumerate((("LT", lt), ("RT", rt))):
            x0 = 10 * F + i * (w / 2)
            bw = w / 2 - 20 * F
            cv.create_rectangle(x0, y0, x0 + bw, y0 + 12 * F, outline="#4a4f5a")
            on = name.lower() in buttons or val >= self.cfg["triggers"]["press"]
            cv.create_rectangle(x0, y0, x0 + bw * val, y0 + 12 * F, fill=ACCENT if on else MUTED, outline="")
            px = x0 + bw * self.cfg["triggers"]["press"]
            cv.create_line(px, y0 - 3, px, y0 + 15 * F, fill=FG)
            act = ACTION_LABEL.get(self.cfg["buttons"][name.lower()], self.cfg["buttons"][name.lower()])
            cv.create_text(x0, y0 + 24 * F, text=f"{name}: {act}", anchor="w", fill=MUTED, font=("Segoe UI", 9))
        # response curve
        gx, gy, gw, gh = 14 * F, 222 * F, w - 28 * F, 120 * F
        cv.create_rectangle(gx, gy, gx + gw, gy + gh, outline="#3a3e47")
        cv.create_rectangle(gx, gy, gx + gw * st["deadzone"], gy + gh, fill="#30333b", outline="")
        pts = []
        for i in range(41):
            m = i / 40
            mag = 0 if m <= st["deadzone"] else min(1, (m - st["deadzone"]) / max(1e-6, st["outer_deadzone"] - st["deadzone"]))
            pts += [gx + m * gw, gy + gh - (mag ** st["curve"]) * gh]
        cv.create_line(*pts, fill=ACCENT, width=2, smooth=True)
        m = math.hypot(lx, ly) if self.cfg["left_stick"] == "cursor" else math.hypot(rx, ry)
        cv.create_line(gx + min(1, m) * gw, gy, gx + min(1, m) * gw, gy + gh, fill=FG, dash=(2, 2))
        cv.create_text(gx, gy + gh + 12 * F, text=f"Tilt → speed (curve {st['curve']:.1f})",
                       anchor="w", fill=MUTED, font=("Segoe UI", 9))
        # trackpad
        ty, th = 380 * F, 110 * F
        cv.create_rectangle(gx, ty, gx + gw, ty + th, outline="#4a4f5a",
                            fill="#30333b" if "pad_click" in buttons else PANEL)
        if has_tp:
            tc = self.cfg["trackpad"]
            if tc["edge_scroll"]:  # shade the scroll strips
                ew = tc["edge_width"]
                cv.create_rectangle(gx + gw * (1 - ew), ty, gx + gw, ty + th, fill="#30333b", outline="")
                cv.create_text(gx + gw * (1 - ew / 2), ty + th / 2, text="↕", fill=MUTED, font=("Segoe UI", 11))
                if tc["edge_scroll_horizontal"]:
                    eh = min(0.5, ew * s.touch_aspect)
                    cv.create_rectangle(gx, ty + th * (1 - eh), gx + gw * (1 - ew), ty + th,
                                        fill="#30333b", outline="")
                    cv.create_text(gx + gw / 2, ty + th * (1 - eh / 2), text="↔", fill=MUTED,
                                   font=("Segoe UI", 11))
            for t in touches:
                px, py = gx + t.x * gw, ty + t.y * th
                cv.create_oval(px - 9 * F, py - 9 * F, px + 9 * F, py + 9 * F, fill=ACCENT, outline="")
            cv.create_text(gx + gw / 2, ty + th + 12 * F, text="Trackpad", fill=MUTED, font=("Segoe UI", 9))
        else:
            cv.create_text(gx + gw / 2, ty + th / 2, text="Trackpad needs D mode", fill=MUTED,
                           font=("Segoe UI", 9))
        # pressed buttons
        txt = "  ".join(sorted(b.upper() for b in buttons)) or "—"
        cv.create_text(gx, ty + th + 34 * F, text=f"Pressed: {txt}", anchor="w", fill=FG, font=("Segoe UI", 9))

    def _tick(self):
        try:
            while True:
                kind, payload = self.engine.events.get_nowait()
                if kind == "toast" and self.cfg["show_toasts"]:
                    self.toast.show(payload)
                elif kind == "status":
                    self.toast.show(payload) if self.cfg["show_toasts"] else None
                elif kind == "config":
                    for fn in self.bound:
                        fn()
                    self._update_tray()
                elif kind == "error":
                    self._log(payload)
        except Exception:
            pass
        v = self.engine.view
        s = v.get("state")
        enabled = self.cfg["enabled"]
        self.toggle_btn.configure(text="Mouse mode: ON" if enabled else "Mouse mode: OFF",
                                  style="Accent.TButton" if enabled else "TButton")
        extra = " · precision" if v.get("precision") else ""
        self.speed_lbl.configure(text=f"Speed {self.cfg['sensitivity']:g}x · {self.cfg['stick_style']}{extra}")
        if self.root.state() != "withdrawn":
            if s is not None and s.connected:
                self.status.configure(text=f"● {s.name}", foreground="#5fd38d")
                self.info_lbl.configure(text=f"Mode: {s.name}\nTrackpad: {'yes' if s.has_touchpad else 'no (X mode)'}"
                                             f"\nTouches: {len(s.touches)}")
                self.raw_lbl.configure(text=s.raw[:64].hex(" "))
            else:
                self.status.configure(text="○ No controller found", foreground=MUTED)
            self._redraw(v)
        self.root.after(33, self._tick)

    def _log(self, text):
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            with open(os.path.join(APP_DIR, "kreomouse.log"), "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass

    # ------------------------------------------------------------------ actions
    def _toggle_enabled(self):
        self.engine.call(self.engine.set_enabled, not self.cfg["enabled"])

    def _reset(self):
        startup = self.cfg["run_at_startup"]
        self.cfg.reset()
        self.cfg["run_at_startup"] = startup
        self.cfg.save_now()
        for fn in self.bound:
            fn()
        self.toast.show("Settings reset")

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()
        if not self.hidden_hint_shown:
            self.hidden_hint_shown = True
            self.toast.show("KreoMouse is still running in the tray", 2200)

    def quit(self):
        if self.tray:
            self.tray.stop()
        self.root.quit()

    # ------------------------------------------------------------------ tray
    def _start_tray(self):
        def on_toggle(icon, item):
            self.engine.call(self.engine.set_enabled, not self.cfg["enabled"])

        def on_style(icon, item):
            new = "trackpad" if self.cfg["stick_style"] == "joystick" else "joystick"
            self.cfg["stick_style"] = new
            self.cfg.save()
            self.engine.events.put(("config", None))

        menu = pystray.Menu(
            pystray.MenuItem("Settings", lambda i, it: self.root.after(0, self.show), default=True),
            pystray.MenuItem("Mouse mode", on_toggle, checked=lambda it: self.cfg["enabled"]),
            pystray.MenuItem("Stick works as trackpad", on_style,
                             checked=lambda it: self.cfg["stick_style"] == "trackpad"),
            pystray.MenuItem("Speed up", lambda i, it: self.engine.call(self.engine.step_sensitivity, 1)),
            pystray.MenuItem("Speed down", lambda i, it: self.engine.call(self.engine.step_sensitivity, -1)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda i, it: self.root.after(0, self.quit)),
        )
        self.tray = pystray.Icon("KreoMouse", tray_image(self.cfg["enabled"]), "KreoMouse", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _update_tray(self):
        if self.tray:
            self.tray.icon = tray_image(self.cfg["enabled"])
            self.tray.title = f"KreoMouse – {'ON' if self.cfg['enabled'] else 'OFF'} · {self.cfg['sensitivity']:g}x"
            try:
                self.tray.update_menu()
            except Exception:
                pass

    def run(self):
        self.root.mainloop()
